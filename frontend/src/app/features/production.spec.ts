import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideRouter } from '@angular/router';
import { FactoryStore } from '../core/store';
import { ProductionComponent } from './production';

describe('production timing summary', () => {
  it('counts active and completed jobs and summarizes scene generation time', () => {
    const jobs = signal([
      {id:'a',channel:'c',project:'uno',kind:'new_video',state:'running',created_at:'2026-12-09T00:00:00Z',updated_at:'2026-12-09T00:10:00Z',error:null,source:null,branding:false},
      {id:'b',channel:'c',project:'dos',kind:'new_video',state:'completed',created_at:'2026-12-09T00:00:00Z',updated_at:'2026-12-09T00:20:00Z',error:null,source:null,branding:false},
    ]);
    const store = {jobs, refreshJobs:()=>{}};
    TestBed.configureTestingModule({imports:[ProductionComponent],providers:[provideHttpClient(),provideRouter([]),{provide:FactoryStore,useValue:store}]});
    const fixture = TestBed.createComponent(ProductionComponent);
    expect(fixture.componentInstance.activeCount()).toBe(1);
    expect(fixture.componentInstance.completedCount()).toBe(1);
    fixture.componentInstance.details.set({
      channel:'c',project:'uno',name:'Uno',status:'completed',story:'',
      scenes:[
        {id:1,status:'completed',generation_seconds:120},
        {id:2,status:'completed',generation_seconds:60,generation_time_estimated:true},
      ],
      total_generation_seconds:180,timed_scene_count:2,generation_time_estimated:true,
    });
    expect(fixture.componentInstance.sceneTimings().length).toBe(2);
    expect(fixture.componentInstance.sceneBar(fixture.componentInstance.sceneTimings()[0])).toBe(100);
    expect(fixture.componentInstance.duration(180)).toContain('3 min');
    fixture.componentInstance.selected.set(jobs()[1]);
    fixture.componentInstance.current.set(jobs()[1]);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Tiempos de generación');
    expect(fixture.nativeElement.textContent).toContain('3 min');
    fixture.destroy();
  });

  it('shows aggregated production errors and recovery-file details', () => {
    const jobs = signal([
      {id:'failed',channel:'c',project:'uno',kind:'audio',state:'failed',created_at:'2026-12-09T00:00:00Z',updated_at:'2026-12-09T00:10:00Z',error:'Falló la producción. Revisa los archivos de recuperación del proyecto.',source:null,branding:false},
    ]);
    const store = {jobs, refreshJobs:()=>{}};
    TestBed.configureTestingModule({imports:[ProductionComponent],providers:[provideHttpClient(),provideRouter([]),{provide:FactoryStore,useValue:store}]});
    const fixture = TestBed.createComponent(ProductionComponent);
    const component = fixture.componentInstance;
    const job = jobs()[0];
    component.selected.set(job);
    component.current.set(job);
    component.events.set([{type:'error',data:{message:'Falló la producción. Revisa los archivos de recuperación del proyecto.'},created_at:'2026-12-09T00:10:00Z'}]);
    component.recovery.set({audio:{status:'timing_error',scene_id:4,duration:9.288,available:6.463},recovery_backups:1});
    component.details.set({channel:'c',project:'uno',name:'Uno',status:'technical_error',story:'',scenes:[{id:4,status:'technical_error'}]});
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('Errores y recuperación');
    expect(text).toContain('La narración excede la duración disponible');
    expect(text).toContain('9.3 s');
    expect(text).toContain('Escena 4');
    expect(text).toContain('recovery_backups/');
    fixture.destroy();
  });

  it('shows creative validation details instead of a generic failure', () => {
    const message='El plan creativo no pas\\u00f3 la validaci\\u00f3n visual de Colombia: la escena 1 no incluye una \\u00e9poca o periodo expl\\u00edcito. No se gener\\u00f3 ning\\u00fan video.';
    const jobs = signal([{id:'creative',channel:'c',project:'uno',kind:'new_video',state:'failed',created_at:'2026-12-09T00:00:00Z',updated_at:'2026-12-09T00:10:00Z',error:message,source:null,branding:false}]);
    const store = {jobs, refreshJobs:()=>{}};
    TestBed.configureTestingModule({imports:[ProductionComponent],providers:[provideHttpClient(),provideRouter([]),{provide:FactoryStore,useValue:store}]});
    const fixture = TestBed.createComponent(ProductionComponent);
    fixture.componentInstance.selected.set(jobs()[0]);
    fixture.componentInstance.current.set(jobs()[0]);
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('validaci\\u00f3n visual de Colombia');
    expect(text).toContain('escena 1');
    expect(text).toContain('No se gener\\u00f3 ning\\u00fan video');
    fixture.destroy();
  });
});
