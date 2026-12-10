import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController,provideHttpClientTesting } from '@angular/common/http/testing';
import { TikTokIntegrationComponent } from './tiktok-integration';

const environment=(name:'sandbox'|'production')=>({environment:name,configured:true,revision:1,redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',default_redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',scopes:['user.info.basic','user.info.profile','user.info.stats','video.list','video.upload'],supported_scopes:['user.info.basic','user.info.profile','user.info.stats','video.list','video.upload']});
const status={configured:true,environment:'sandbox' as const,revision:1,redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',environments:{sandbox:environment('sandbox'),production:environment('production')},accounts:[]};

describe('TikTok Desktop OAuth contract',()=>{
 it('selects an environment and starts authorization with it',()=>{
  TestBed.configureTestingModule({imports:[TikTokIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(TikTokIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/tiktok';
  http.expectOne(base).flush(status);
  fixture.componentInstance.setEnvironment('production');
  fixture.componentInstance.connect('production');
  const request=http.expectOne(`${base}/authorize`);expect(request.request.body).toEqual({environment:'production'});
  request.flush({authorization_url:'https://www.tiktok.com/v2/auth/authorize/',expires_in:600,environment:'production',redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',scopes:['user.info.basic']});
  fixture.destroy();http.verify();
 });
 it('saves independent environment credentials and requested scopes',()=>{
  TestBed.configureTestingModule({imports:[TikTokIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(TikTokIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/tiktok';
  http.expectOne(base).flush(status);
  const component=fixture.componentInstance;component.setEnvironment('production');component.key='client_key_123456';component.secret='client_secret_123456';
  component.configure();
  const request=http.expectOne(`${base}/credentials`);expect(request.request.body.environment).toBe('production');expect(request.request.body.scopes).toContain('video.upload');
  request.flush({configured:true,environment:'production',revision:1,redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',scopes:['user.info.basic']});
  http.expectOne(base).flush(status);
  fixture.destroy();http.verify();
 });
});
