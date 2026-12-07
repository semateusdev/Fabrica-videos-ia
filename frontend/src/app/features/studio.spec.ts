import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideRouter } from '@angular/router';
import { StudioComponent } from './studio';

describe('studio audio deliveries', () => {
  it('offers narrated, sound-only and narration-free deliveries for export', () => {
    TestBed.configureTestingModule({imports:[StudioComponent],providers:[provideHttpClient(),provideRouter([])]});
    const fixture=TestBed.createComponent(StudioComponent);
    fixture.componentInstance.artifacts.set([
      {path:'final/video_narrado_a.mp4',size:1},
      {path:'final/video_sonido_b.mp4',size:1},
      {path:'final/video_sin_narracion_c.mp4',size:1},
      {path:'final/video_final.mp4',size:1},
    ]);
    expect(fixture.componentInstance.audioVideos().length).toBe(3);
    fixture.destroy();
  });
});
