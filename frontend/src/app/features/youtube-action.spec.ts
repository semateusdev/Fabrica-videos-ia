import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { YouTubeActionComponent } from './youtube-action';

describe('YouTube explicit upload approval',()=>{
  it('requires explicit selections and sends the exact destination and artifact',()=>{
    TestBed.configureTestingModule({imports:[YouTubeActionComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(YouTubeActionComponent);const http=TestBed.inject(HttpTestingController);
    const base='http://127.0.0.1:8765/api';
    const item={id:'pub',channel_id:'channel',project_id:'video',platform:'youtube',account_id:'UC123',artifact_hash:'a'.repeat(64),configuration_revision:2,publication_revision:1,state:'awaiting_authorization',created_at:'2026',updated_at:'2026',metadata:{title:'Tema',description:'Texto',hashtags:[]},metadata_revision:3,recommended_at:null,recommendation_timezone:null,rationale:null};
    fixture.componentRef.setInput('item',item);fixture.detectChanges();
    http.expectOne(`${base}/publishing/publications/pub/youtube-attempt`).flush({attempt:null,history:[],automatic:{basis:'analytics_informed',sample_size:3,measured_from:'2026-11-01T12:00:00Z',measured_to:'2026-12-01T12:00:00Z'}});
    http.expectOne(`${base}/integrations/youtube`).flush({configured:true,revision:1,authorization:'idle',accounts:[{channel_id:'UC123',channel_name:'Destino real',state:'connected',scopes:[],verified_at:'2026'}]});
    fixture.detectChanges();expect(fixture.nativeElement.textContent).toContain('3 publicaciones');expect(fixture.nativeElement.textContent).toContain('no una predicción causal');expect(fixture.nativeElement.textContent).toContain('Destino real');expect(fixture.nativeElement.textContent).toContain(item.artifact_hash);
    expect(fixture.nativeElement.querySelector('button').disabled).toBe(true);
    const c=fixture.componentInstance;c.category='22';c.kids='yes';c.synthetic='yes';c.confirmed=true;c.approve();
    const request=http.expectOne(`${base}/publishing/publications/pub/youtube-approval`);
    expect(request.request.body.account_id).toBe('UC123');expect(request.request.body.artifact_hash).toBe(item.artifact_hash);
    expect(request.request.body.confirmed).toBe(true);expect(request.request.body.privacy).toBe('private');
    request.flush({id:'attempt',publication_id:'pub',account_id:'UC123',artifact_hash:item.artifact_hash,metadata_revision:3,total_bytes:10,offset:0,remote_id:null,state:'reserved',public_url:null,last_reconciled_at:null,error_code:null});
    expect(c.attempt()?.state).toBe('reserved');http.verify();
  });
  it('requires confirmation before scheduling the approved attempt',()=>{
    TestBed.configureTestingModule({imports:[YouTubeActionComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(YouTubeActionComponent),http=TestBed.inject(HttpTestingController);
    const base='http://127.0.0.1:8765/api';
    fixture.componentRef.setInput('item',{id:'pub',channel_id:'c',project_id:'v',platform:'youtube',account_id:'UC1',artifact_hash:'a'.repeat(64),configuration_revision:1,publication_revision:1,state:'awaiting_user_approval',created_at:'',updated_at:'',metadata:{title:'Tema',description:'',hashtags:[]},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null});fixture.detectChanges();
    http.expectOne(`${base}/publishing/publications/pub/youtube-attempt`).flush({attempt:{id:'a',state:'reserved'},history:[]});
    http.expectOne(`${base}/publishing/youtube-attempts/a/schedule`).flush({schedule:null});
    http.expectOne(`${base}/integrations/youtube`).flush({accounts:[{channel_id:'UC1',channel_name:'Destino',state:'connected'}]});fixture.detectChanges();
    const c=fixture.componentInstance;c.scheduleTime='2027-01-10T15:00';c.saveSchedule();http.expectNone(`${base}/publishing/youtube-attempts/a/schedule`);
    c.scheduleConfirmed=true;c.saveSchedule();const request=http.expectOne(`${base}/publishing/youtube-attempts/a/schedule`);
    expect(request.request.body).toEqual({scheduled_at:'2027-01-10T15:00:00.000Z',confirmed:true});
    request.flush({attempt_id:'a',publication_id:'pub',scheduled_at:'2027-01-10T15:00:00+00:00',state:'scheduled',reason:null});
    expect(c.scheduledActive()).toBe(true);http.verify();
  });
  it('binds native publication to an explicit public-schedule approval',()=>{
    TestBed.configureTestingModule({imports:[YouTubeActionComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(YouTubeActionComponent),http=TestBed.inject(HttpTestingController);
    const base='http://127.0.0.1:8765/api';
    fixture.componentRef.setInput('item',{id:'pub',channel_id:'c',project_id:'v',platform:'youtube',account_id:'UC1',artifact_hash:'a'.repeat(64),configuration_revision:1,publication_revision:1,state:'awaiting_user_approval',created_at:'',updated_at:'',metadata:{title:'Tema',description:'',hashtags:[]},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null});fixture.detectChanges();
    http.expectOne(`${base}/publishing/publications/pub/youtube-attempt`).flush({attempt:null,history:[]});
    http.expectOne(`${base}/integrations/youtube`).flush({accounts:[{channel_id:'UC1',channel_name:'Destino',state:'connected'}]});
    const c=fixture.componentInstance;c.native=true;c.nativeChanged();c.nativeTime='2027-01-10T15:00';c.category='22';c.kids='yes';c.synthetic='yes';c.confirmed=true;fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('publicación pública programada en YouTube');
    c.approve();const request=http.expectOne(`${base}/publishing/publications/pub/youtube-approval`);
    expect(request.request.body.publish_at).toBe('2027-01-10T15:00:00.000Z');expect(request.request.body.privacy).toBe('private');
    request.flush({id:'a',state:'reserved',native_publish_at:'2027-01-10T15:00:00Z'});fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('YouTube debe confirmar la programación');
    c.startNativeUpload();http.expectNone(`${base}/publishing/youtube-attempts/a/schedule`);http.verify();
  });
});
