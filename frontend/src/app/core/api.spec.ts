import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Api } from './api';

describe('local API client', () => {
  let api: Api;
  let http: HttpTestingController;
  beforeEach(() => { TestBed.configureTestingModule({providers:[provideHttpClient(),provideHttpClientTesting()]}); api=TestBed.inject(Api); http=TestBed.inject(HttpTestingController); });
  afterEach(() => http.verify());
  it('encodes media paths without downloading the media', () => {
    expect(api.media('timo','proyecto','final/clip 1.mp4')).toBe('http://127.0.0.1:8765/api/projects/timo/proyecto/media/final/clip%201.mp4');
  });
  it('submits postproduction with the real contract', () => {
    const body={channel:'timo',project:'demo',source:'final/video_sonido.mp4'};
    api.submit('postproduction',body).subscribe();
    const request=http.expectOne('http://127.0.0.1:8765/api/jobs/postproduction');
    expect(request.request.method).toBe('POST'); expect(request.request.body).toEqual(body); request.flush({id:'job'});
  });
  it('creates a selected-scene version with the real contract', () => {
    api.createVersion('colombia_antano','capitulo', 'scenes', [2,4]).subscribe();
    const request=http.expectOne('http://127.0.0.1:8765/api/projects/version');
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({channel:'colombia_antano',project:'capitulo',mode:'scenes',scenes:[2,4]});
    request.flush({id:'job'});
  });
});
