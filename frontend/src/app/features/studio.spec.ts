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

  it('summarizes per-scene generation time', () => {
    TestBed.configureTestingModule({imports:[StudioComponent],providers:[provideHttpClient(),provideRouter([])]});
    const fixture=TestBed.createComponent(StudioComponent);
    fixture.componentInstance.details.set({
      channel:'c',project:'p',name:'Proyecto',status:'completed',story:'',
      scenes:[
        {id:1,status:'completed',generation_seconds:120},
        {id:2,status:'completed',generation_seconds:60,generation_time_estimated:true},
      ],
      total_generation_seconds:180,timed_scene_count:2,generation_time_estimated:true,
    });
    expect(fixture.componentInstance.timedScenes().length).toBe(2);
    expect(fixture.componentInstance.totalGeneration()).toBe(180);
    expect(fixture.componentInstance.sceneBar(fixture.componentInstance.timedScenes()[0])).toBe(100);
    expect(fixture.componentInstance.duration(180)).toContain('3 min');
    fixture.componentInstance.channel='c';fixture.componentInstance.project='p';fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Tiempos de generación');
    expect(fixture.nativeElement.textContent).toContain('3 min');
    fixture.destroy();
  });

  it('validates and tracks selected scenes for a new version', () => {
    TestBed.configureTestingModule({imports:[StudioComponent],providers:[provideHttpClient(),provideRouter([])]});
    const fixture=TestBed.createComponent(StudioComponent);
    fixture.componentInstance.details.set({
      channel:'c',project:'p',name:'Proyecto',status:'completed',story:'',
      scenes:[{id:1,status:'completed'},{id:2,status:'completed'},{id:3,status:'technical_error'}],
      partial_version_available:true,
    });
    fixture.componentInstance.versionMode='scenes';
    fixture.componentInstance.createVersion();
    expect(fixture.componentInstance.versionError()).toContain('al menos una escena');
    fixture.componentInstance.toggleVersionScene(2,true);
    expect(fixture.componentInstance.versionSceneCount()).toBe(1);
    fixture.componentInstance.toggleVersionScene(2,false);
    expect(fixture.componentInstance.versionSceneCount()).toBe(0);
    fixture.destroy();
  });
});
