import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController,provideHttpClientTesting } from '@angular/common/http/testing';
import { YouTubeIntegrationComponent } from './youtube-integration';

describe('YouTube OAuth contract',()=>{
 it('sends only the capability fields selected by the authorization mode',()=>{
  TestBed.configureTestingModule({imports:[YouTubeIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(YouTubeIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/youtube';
  http.expectOne(base).flush({configured:true,revision:1,authorization:'idle',accounts:[]});fixture.detectChanges();
  const click=(label:string)=>{const button=(Array.from(fixture.nativeElement.querySelectorAll('button')) as HTMLButtonElement[]).find(item=>item.textContent?.trim()===label);expect(button).toBeTruthy();button!.click();};
  click('Conectar para lectura');let request=http.expectOne(`${base}/authorize`);expect(request.request.body).toEqual({});request.flush({authorization_url:'https://accounts.example/read',expires_in:180});
  click('Solicitar permiso de carga');request=http.expectOne(`${base}/authorize`);expect(request.request.body).toEqual({upload:true});request.flush({authorization_url:'https://accounts.example/publish',expires_in:180});
  click('Solicitar gestión de programaciones');request=http.expectOne(`${base}/authorize`);expect(request.request.body).toEqual({upload:true,manage:true});request.flush({authorization_url:'https://accounts.example/manage',expires_in:180});
  fixture.destroy();http.verify();
 });
});

describe('YouTube metrics authorization',()=>{
 it('requires an explicit action for a named account and can turn collection off',()=>{
  TestBed.configureTestingModule({imports:[YouTubeIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(YouTubeIntegrationComponent),http=TestBed.inject(HttpTestingController);
  const base='http://127.0.0.1:8765/api/integrations/youtube';
  const status={configured:true,revision:1,authorization:'idle',accounts:[{channel_id:'UC1',channel_name:'Canal de prueba',state:'connected',scopes:[],verified_at:'2026-01-01',metrics_enabled:false}]};
  http.expectOne(base).flush(status);fixture.detectChanges();
  expect(fixture.nativeElement.textContent).toContain('Canal de prueba · UC1: estadísticas desactivadas');
  fixture.componentInstance.setMetrics('UC1',true);
  const enable=http.expectOne(`${base}/accounts/UC1/metrics-consent`);expect(enable.request.body).toEqual({enabled:true});enable.flush({enabled:true});
  http.expectOne(base).flush({...status,accounts:[{...status.accounts[0],metrics_enabled:true}]});fixture.detectChanges();
  expect(fixture.nativeElement.textContent).toContain('estadísticas autorizadas');
  fixture.componentInstance.setMetrics('UC1',false);
  const disable=http.expectOne(`${base}/accounts/UC1/metrics-consent`);expect(disable.request.body).toEqual({enabled:false});disable.flush({enabled:false});
  http.expectOne(base).flush(status);http.verify();
 });
});
