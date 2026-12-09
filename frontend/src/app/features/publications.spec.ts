import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { PublicationsComponent } from './publications';
import { Api,PublicationEvent } from '../core/api';
import { Subject } from 'rxjs';
import { vi } from 'vitest';

describe('publication preparation',()=>{
  it('shows a persisted manual preparation and saves a metadata revision',()=>{
    TestBed.configureTestingModule({imports:[PublicationsComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const events=new Subject<PublicationEvent>();vi.spyOn(TestBed.inject(Api),'publicationEvents').mockReturnValue(events);
    const fixture=TestBed.createComponent(PublicationsComponent);const http=TestBed.inject(HttpTestingController);
    const base='http://127.0.0.1:8765/api/publishing/publications';
    const item={id:'abc',channel_id:'sample',project_id:'project',platform:'tiktok',account_id:null,artifact_hash:'a'.repeat(64),configuration_revision:1,publication_revision:1,state:'manual_action_required',created_at:'2026-12-07T14:00:00Z',updated_at:'2026-12-07T14:00:00Z',metadata:{title:'Tema',description:'',hashtags:[]},metadata_revision:1,recommended_at:'2026-12-07T15:00:00Z',recommendation_timezone:'America/Bogota',rationale:'cold start'};
    http.expectOne(base).flush([item]);http.expectOne('http://127.0.0.1:8765/api/publishing/pause').flush({global_paused:true,channel_paused:false});fixture.detectChanges();
    fixture.componentInstance.select(item);fixture.detectChanges();
    http.expectOne(`${base}/abc/manual-media`).flush({inspection:{state:'pending',attempts:0,updated_at:'2026-12-07T14:00:00Z',reason:null}});
    http.expectOne(`${base}/abc/tiktok-attempt`).flush({attempt:null,history:[]});
    expect(fixture.nativeElement.textContent).toContain('Acción manual');
    expect(fixture.nativeElement.textContent).toContain('La programación autorizada se muestra en el detalle de carga');
    fixture.componentInstance.title='Tema revisado';fixture.componentInstance.hashtags='#historia';fixture.componentInstance.save();
    const request=http.expectOne(`${base}/abc/metadata`);
    expect(request.request.body.expected_revision).toBe(1);
    expect(request.request.body.hashtags).toEqual(['#historia']);
    request.flush({...item,metadata:{title:'Tema revisado',description:'',hashtags:['#historia']},metadata_revision:2});
    expect(fixture.componentInstance.selected()?.metadata_revision).toBe(2);http.verify();
  });
  it('refreshes state events without overwriting an unsaved edit',()=>{
    TestBed.configureTestingModule({imports:[PublicationsComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const events=new Subject<PublicationEvent>();vi.spyOn(TestBed.inject(Api),'publicationEvents').mockReturnValue(events);
    const fixture=TestBed.createComponent(PublicationsComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/publishing/publications';
    const item={id:'p',channel_id:'c',project_id:'v',platform:'youtube',account_id:null,artifact_hash:'a'.repeat(64),configuration_revision:1,publication_revision:1,state:'preparing',created_at:'',updated_at:'',metadata:{title:'Original',description:'',hashtags:[]},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null};
    http.expectOne(base).flush([item]);http.expectOne('http://127.0.0.1:8765/api/publishing/pause').flush({global_paused:true,channel_paused:false});
    fixture.componentInstance.select(item);fixture.componentInstance.title='Mi edición';
    events.next({type:'publication_state',id:1,publication_id:'p',state:'processing'});
    events.next({type:'publication_state',id:2,publication_id:'p',state:'published'});
    const requests=http.match(base);expect(requests.length).toBe(2);
    requests[1].flush([{...item,state:'published',metadata:{title:'Cambiado',description:'',hashtags:[]},metadata_revision:2}]);
    requests[0].flush([{...item,state:'processing'}]);
    expect(fixture.componentInstance.title).toBe('Mi edición');expect(fixture.componentInstance.selected()?.state).toBe('published');
    expect(fixture.componentInstance.selected()?.metadata_revision).toBe(1);fixture.destroy();http.verify();
  });
});
