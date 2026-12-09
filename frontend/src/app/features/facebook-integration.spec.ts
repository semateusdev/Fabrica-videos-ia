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

  it('connects a direct Page token without a redirect URI and clears secrets',()=>{
    TestBed.configureTestingModule({imports:[FacebookIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(FacebookIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/facebook';
    http.expectOne(base).flush({configured:false,revision:0,redirect_uri:null,direct_app_ids:[],pages:[]});
    const c=fixture.componentInstance;c.token='page-token-123456';c.connectionAppId='123456789';c.connectionSecret='secret-123456789';c.connectToken();
    const request=http.expectOne(`${base}/page-token`);
    expect(request.request.body).toEqual({page_access_token:'page-token-123456',app_id:'123456789',app_secret:'secret-123456789'});
    request.flush({configured:true,revision:0,redirect_uri:null,oauth_configured:false,direct_app_ids:['123456789'],pages:[{
      page_id:'1301603913044510',page_name:'Colombia de Antaño',state:'connected',scopes:['pages_show_list','pages_read_engagement','pages_manage_posts'],
      tasks:[],verified_at:'2026',connection_method:'page_token',app_id:'123456789',application_name:'VideoFactory',
      token_type:'PAGE',token_expires_at:'2026-12-10T00:00:00Z',data_access_expires_at:'2026-12-20T00:00:00Z',
      token_expiration:'expiring',data_access_expiration:'valid',permission_state:'granted',publishing_ready:true,
      has_page_token:true,last_checked_at:'2026',last_check_error:null,next_check_at:'2026',check_failures:0,connection_alert:null
    }]});
    fixture.detectChanges();
    expect(c.token).toBe('');expect(c.connectionSecret).toBe('');
    expect(fixture.nativeElement.textContent).toContain('Colombia de Antaño');
    expect(fixture.nativeElement.textContent).toContain('1301603913044510');
    expect(fixture.nativeElement.textContent).toContain('Token de página');
    http.verify();
  });
  it('binds a token replacement request to the selected page',()=>{
    TestBed.configureTestingModule({imports:[FacebookIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
    const fixture=TestBed.createComponent(FacebookIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/facebook';
    http.expectOne(base).flush({configured:true,revision:0,redirect_uri:null,direct_app_ids:['123456789'],pages:[]});
    const c=fixture.componentInstance;c.replaceToken({page_id:'1301603913044510',page_name:'Colombia de Antano',state:'connected',scopes:[],tasks:[],verified_at:'2026'} as any);
    c.token='page-token-123456';c.connectToken();
    const request=http.expectOne(`${base}/page-token`);
    expect(request.request.body).toEqual({page_access_token:'page-token-123456',expected_page_id:'1301603913044510'});
    request.flush({configured:true,revision:0,redirect_uri:null,oauth_configured:false,direct_app_ids:['123456789'],pages:[]});
    http.verify();
  });
});
