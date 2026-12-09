import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController,provideHttpClientTesting } from '@angular/common/http/testing';
import { TikTokIntegrationComponent } from './tiktok-integration';

describe('TikTok OAuth contract',()=>{
 it('starts authorization with an empty request body',()=>{
  TestBed.configureTestingModule({imports:[TikTokIntegrationComponent],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const fixture=TestBed.createComponent(TikTokIntegrationComponent),http=TestBed.inject(HttpTestingController),base='http://127.0.0.1:8765/api/integrations/tiktok';
  http.expectOne(base).flush({configured:true,revision:1,redirect_uri:'https://example.org/callback',accounts:[]});
  fixture.componentInstance.authorize();
  const request=http.expectOne(`${base}/authorize`);expect(request.request.body).toEqual({});
  request.flush({authorization_url:'https://www.tiktok.com/v2/auth/authorize/',expires_in:600});
  fixture.destroy();http.verify();
 });
});
