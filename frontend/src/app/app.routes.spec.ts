import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { routes } from './app.routes';

describe('informational navigation', () => {
  it('shows the correct section after navigating between the final menu entries', async () => {
    TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting(),provideRouter(routes)]});
    const harness=await RouterTestingHarness.create();
    const http=TestBed.inject(HttpTestingController);
    await harness.navigateByUrl('/recursos');
    expect(harness.routeNativeElement?.textContent).toContain('Recursos del proyecto');
    await harness.navigateByUrl('/estadisticas');
    http.expectOne('http://127.0.0.1:8765/api/usage').flush({states:[]});
    harness.detectChanges();
    expect(harness.routeNativeElement?.textContent).toContain('Uso financiero registrado');
    await harness.navigateByUrl('/configuracion');
    http.expectOne('http://127.0.0.1:8765/api/services').flush({comfyui:{available:true},ollama:{available:false}});
    http.expectOne('http://127.0.0.1:8765/api/providers').flush({mode:'local',providers:[]});
    http.expectOne('http://127.0.0.1:8765/api/integrations/telegram').flush({configured:false,recipient_verified:false});
    http.expectOne('http://127.0.0.1:8765/api/integrations/youtube').flush({configured:false,revision:0,accounts:[],authorization:'idle'});
    http.expectOne('http://127.0.0.1:8765/api/integrations/facebook').flush({configured:false,revision:0,redirect_uri:null,pages:[]});
    http.expectOne('http://127.0.0.1:8765/api/integrations/tiktok').flush({configured:false,revision:0,redirect_uri:null,environment:'sandbox',environments:{sandbox:{environment:'sandbox',configured:false,revision:0,redirect_uri:null,default_redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',scopes:[],supported_scopes:[]},production:{environment:'production',configured:false,revision:0,redirect_uri:null,default_redirect_uri:'http://127.0.0.1:8000/api/auth/tiktok/callback',scopes:[],supported_scopes:[]}},accounts:[]});
    harness.detectChanges();
    expect(harness.routeNativeElement?.textContent).toContain('Conexión local');
    expect(harness.routeNativeElement?.textContent).toContain('Integraciones');
    http.verify();
  });
});
