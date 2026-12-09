import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { FacebookIntegrationComponent } from './facebook-integration';

describe('Facebook setup',()=>{
 it('displays verified pages and clears the OAuth callback after verification',()=>{
  TestBed.configureTestingModule({imports:[FacebookIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(FacebookIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/facebook';
  http.expectOne(base).flush({configured:true,revision:1,redirect_uri:'https://example.org/callback',pages:[]});
  const c=fixture.componentInstance;c.authorize();const authorize=http.expectOne(`${base}/authorize`);expect(authorize.request.body).toEqual({});authorize.flush({authorization_url:'https://www.facebook.com/dialog',expires_in:600});
  c.callback='https://example.org/callback?code=example&state=example';c.complete();
  const request=http.expectOne(`${base}/callback`);expect(request.request.body.callback_url).toContain('code=');
  request.flush({configured:true,revision:1,redirect_uri:'https://example.org/callback',pages:[{page_id:'111',page_name:'Página real',state:'connected',scopes:['pages_show_list'],tasks:['CREATE_CONTENT'],verified_at:'2026'}]});fixture.detectChanges();
  expect(c.callback).toBe('');expect(c.authUrl()).toBe('');expect(fixture.nativeElement.textContent).toContain('Página real');
  expect(fixture.nativeElement.textContent).toContain('111');http.verify();
 });
});
