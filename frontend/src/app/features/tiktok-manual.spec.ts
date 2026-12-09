import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController,provideHttpClientTesting } from '@angular/common/http/testing';
import { TikTokManualComponent } from './tiktok-manual';

describe('TikTok manual preparation',()=>{
 it('labels the reminder as manual and sends only the chosen reminder time',()=>{
  TestBed.configureTestingModule({imports:[TikTokManualComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(TikTokManualComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api';
  fixture.componentRef.setInput('item',{id:'p',channel_id:'c',project_id:'v',platform:'tiktok',account_id:null,artifact_hash:'a'.repeat(64),configuration_revision:1,publication_revision:1,state:'manual_action_required',created_at:'',updated_at:'',metadata:{title:'Tema',description:'Texto',hashtags:['#historia']},metadata_revision:1,recommended_at:null,recommendation_timezone:'America/Bogota',rationale:null,manual_reminder_at:'2027-01-10T15:00:00Z'});
  fixture.detectChanges();expect(fixture.nativeElement.textContent).toContain('no lo ha subido ni publicado');
  http.expectOne(`${base}/publishing/publications/p/manual-media`).flush({inspection:{state:'done',attempts:1,updated_at:'2026-01-01',reason:null,derivative:{state:'ready',artifact_hash:'b'.repeat(64),source_hash:'a'.repeat(64),report:null}}});fixture.detectChanges();
  expect(fixture.nativeElement.textContent).toContain('Inspección automática: completada');
  expect(fixture.nativeElement.textContent).toContain('Descargar copia técnica verificada');
  expect(fixture.nativeElement.textContent).toContain('Recordatorio manual');
  expect(fixture.nativeElement.querySelector('a').href).toContain('/publications/p/download');
  const c=fixture.componentInstance;c.dueTime='2027-01-11T15:00';c.schedule();
  const request=http.expectOne(`${base}/publishing/publications/p/manual-reminder`);
  expect(request.request.body).toEqual({due_at:'2027-01-11T15:00:00.000Z'});request.flush({state:'pending'});http.verify();
 });
});
