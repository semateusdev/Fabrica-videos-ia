import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { FacebookActionComponent } from './facebook-action';

describe('Facebook Reel approval',()=>{
 it('requires the verified page and explicit public consent',()=>{
  TestBed.configureTestingModule({imports:[FacebookActionComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(FacebookActionComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api';
  fixture.componentRef.setInput('item',{id:'p',channel_id:'c',project_id:'v',platform:'facebook',account_id:'111',artifact_hash:'a'.repeat(64),configuration_revision:2,publication_revision:1,state:'awaiting_authorization',created_at:'',updated_at:'',metadata:{title:'Tema',description:'Texto',hashtags:['#historia']},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null});
  fixture.detectChanges();http.expectOne(`${base}/publishing/publications/p/facebook-attempt`).flush({attempt:null});
  http.expectOne(`${base}/integrations/facebook`).flush({pages:[{page_id:'111',page_name:'Página real',state:'connected'}]});fixture.detectChanges();
  expect(fixture.nativeElement.textContent).toContain('Página real');expect(fixture.nativeElement.textContent).toContain('publicación pública');
  const c=fixture.componentInstance;c.synthetic='yes';c.approve();http.expectNone(`${base}/publishing/publications/p/facebook-approval`);
  c.confirmed=true;c.approve();const request=http.expectOne(`${base}/publishing/publications/p/facebook-approval`);
  expect(request.request.body).toMatchObject({account_id:'111',is_ai_generated:true,video_state:'PUBLISHED',confirmed:true});
  request.flush({id:'a',state:'reserved',account_id:'111',offset:0,total_bytes:10,video_id:null});
  expect(c.attempt()?.state).toBe('reserved');http.verify();
 });
 it('shows when automatic status checks require attention',()=>{
  TestBed.configureTestingModule({imports:[FacebookActionComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(FacebookActionComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api';
  fixture.componentRef.setInput('item',{id:'p',channel_id:'c',project_id:'v',platform:'facebook',account_id:'111',artifact_hash:'a'.repeat(64),configuration_revision:2,publication_revision:1,state:'processing',created_at:'',updated_at:'',metadata:{title:'Tema',description:'',hashtags:[]},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null});fixture.detectChanges();
  http.expectOne(`${base}/publishing/publications/p/facebook-attempt`).flush({attempt:{id:'a',state:'processing',offset:10,total_bytes:10,video_id:'123'},monitor:{state:'manual_action_required'}});
  http.expectOne(`${base}/integrations/facebook`).flush({pages:[{page_id:'111',page_name:'Página real',state:'connected'}]});fixture.detectChanges();
  expect(fixture.nativeElement.textContent).toContain('La consulta automática se detuvo');http.verify();
 });
});
