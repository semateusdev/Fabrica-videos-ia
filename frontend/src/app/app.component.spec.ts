import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { AppComponent } from './app.component';

describe('application shell', () => {
  it('renders navigation and shows backend connection state', async () => {
    await TestBed.configureTestingModule({imports:[AppComponent],providers:[provideHttpClient(),provideHttpClientTesting(),provideRouter([])]}).compileComponents();
    const fixture=TestBed.createComponent(AppComponent); fixture.detectChanges();
    const http=TestBed.inject(HttpTestingController);
    http.expectOne('http://127.0.0.1:8765/api/channels').flush([]);
    http.expectOne('http://127.0.0.1:8765/api/projects').flush([]);
    http.expectOne('http://127.0.0.1:8765/api/jobs').flush([]);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Motor local activo');
    expect(fixture.nativeElement.querySelectorAll('nav a').length).toBe(9);
    expect(fixture.nativeElement.querySelector('a[aria-label="Publicaciones"]')).not.toBeNull();
    fixture.destroy();
  });
});
