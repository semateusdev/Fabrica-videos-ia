import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { FactoryStore } from '../core/store';
import { HomeComponent } from './home';

describe('production capabilities', () => {
  it('uses the selected strategy limits and channel defaults', () => {
    const channels=signal([{id:'cosmos',name:'Cosmos',strategy:'direct_t2v',input_type:'story',default_scene_count:2,default_scene_duration:7,narration_enabled:false,export_profile:'square_720',generation_format:'square'}]);
    const store={channels,projects:signal([]),activeJobs:signal([]),progress:signal({}),online:signal(true),refreshJobs:()=>{}};
    TestBed.configureTestingModule({imports:[HomeComponent],providers:[provideHttpClient(),provideHttpClientTesting(),provideRouter([]),{provide:FactoryStore,useValue:store}]});
    const fixture=TestBed.createComponent(HomeComponent);
    const http=TestBed.inject(HttpTestingController);
    http.expectOne('http://127.0.0.1:8765/api/production-strategies').flush([{id:'direct_t2v',name:'Texto a video',available_for_new_channels:true,input_types:['story'],workflows:['approved'],models:[],duration_seconds:{min:3,max:8},requires_reference_image:false,resolution:'480x864',aspect_ratio:'9:16',lora_options:[],generation_formats:[{id:'square',name:'Cuadrado',aspect_ratio:'1:1',megapixels:0.4}]}]);
    const component=fixture.componentInstance;
    component.selectChannel('cosmos');
    expect(component.form.controls.scenes.value).toBe(2);
    expect(component.form.controls.duration.value).toBe(7);
    expect(component.durationOptions()).toEqual([3,4,5,6,7,8]);
    component.advanced.set(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Formato de generación: Cuadrado · 1:1');
    component.form.controls.duration.setValue(9);
    component.submit();
    expect(component.error()).toContain('duración compatible');
    http.expectNone('http://127.0.0.1:8765/api/jobs/new-video');
    fixture.destroy();
    http.verify();
  });
});
