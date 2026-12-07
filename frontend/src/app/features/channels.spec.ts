import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ChannelsComponent } from './channels';
import { ChannelDraft } from '../core/models';

describe('channel editor', () => {
  let fixture:ComponentFixture<ChannelsComponent>;
  let http:HttpTestingController;
  const base='http://127.0.0.1:8765/api';
  const draft:ChannelDraft={name:'Personalizado',description:'',theme:'',audience:'',language:'es',cover:null,reference_image:null,input_type:'topic',research_strategy:'none',strategy:'direct_t2v',generation_format:'vertical',i2v_lora:'turbo',objectives:'',categories:[],narrative_tone:'',storytelling_style:'',editorial_instructions:'',visual_instructions:'',negative_instructions:'',required_elements:[],prohibited_elements:[],character_description:'',character_consistency:'',default_scene_count:3,default_scene_duration:5,audio_voice:'es-MX-JorgeNeural',narration_language:null,narration_enabled:true,narration_volume:1,original_audio_enabled:true,audio_ambient_volume:.25,audio_ducking:true,audio_loudness_lufs:-16,ambience_category:'none',ambience_asset:null,ambience_volume:.45,sound_effects:false,effects_volume:.7,effect_assets:{},timo_ambience_enabled:true,timo_effects_enabled:true,timo_ambience_volume:.45,timo_effects_volume:.7,subtitles:true,subtitle_mode:'burn',subtitle_font_size:10,subtitle_color:'#FFFFFF',subtitle_outline_color:'#000000',subtitle_position:'bottom',subtitle_words_per_phrase:4,watermark:null,watermark_enabled:false,watermark_position:'top_right',watermark_width:290,thumbnail:true,export_profile:'source',max_production_budget:null,llm_provider:null,llm_model:null,llm_reasoning:null,llm_max_tokens:null};
  beforeEach(async()=>{
    TestBed.configureTestingModule({imports:[ChannelsComponent],providers:[provideHttpClient(),provideHttpClientTesting(),provideRouter([])]});
    fixture=TestBed.createComponent(ChannelsComponent);http=TestBed.inject(HttpTestingController);
    http.expectOne(`${base}/channels`).flush([]);
    http.expectOne(`${base}/channel-templates`).flush([{id:'custom',name:'Personalizado',settings:draft},{id:'mystery',name:'Misterio',settings:{...draft,theme:'Misterio'}}]);
    http.expectOne(`${base}/llm-options`).flush({models:[]});
    http.expectOne(`${base}/production-strategies`).flush([
      {id:'direct_t2v',name:'Texto a video',available_for_new_channels:true,input_types:['topic','story'],workflows:['approved'],models:[],duration_seconds:{min:1,max:8},requires_reference_image:false,resolution:'576x1024',aspect_ratio:'9:16',lora_options:[],generation_formats:[{id:'vertical',name:'Vertical',aspect_ratio:'9:16',megapixels:0.4}]},
      {id:'reference_i2v',name:'Imagen a video',available_for_new_channels:false,input_types:['story'],workflows:['approved'],models:[],duration_seconds:{min:1,max:5},requires_reference_image:true,resolution:'576x1024',aspect_ratio:'9:16',lora_options:['none'],generation_formats:[{id:'vertical',name:'Vertical',aspect_ratio:'9:16',megapixels:0.4}]}
    ]);
    for(const kind of ['covers','references','watermarks','sounds'])http.expectOne(`${base}/channel-assets/${kind}`).flush({items:kind==='covers'?['a'.repeat(64)+'.png']:[],next_cursor:null});
    fixture.detectChanges(); await fixture.whenStable();
  });
  afterEach(()=>http.verify());
  it('creates a channel from a template with editable identity and settings',async()=>{
    const component=fixture.componentInstance;
    component.begin(); component.selectTemplate('mystery'); fixture.detectChanges(); await fixture.whenStable();
    const inputs=fixture.nativeElement.querySelectorAll('input');
    inputs[0].value='Misterios universales';inputs[0].dispatchEvent(new Event('input'));
    inputs[1].value='misterios_universales';inputs[1].dispatchEvent(new Event('input'));
    fixture.detectChanges(); await fixture.whenStable();
    expect(component.draft()?.name).toBe('Misterios universales');
    expect(component.dirty()).toBe(true);
    component.save();
    const request=http.expectOne(`${base}/channels`);
    expect(request.request.body.id).toBe('misterios_universales');
    expect(request.request.body.theme).toBe('Misterio');
    expect(request.request.body.logo).toBeUndefined();
    request.flush({...request.request.body,revision:1,archived:false,production_available:true});
    const channelRequests=http.match(`${base}/channels`);expect(channelRequests.length).toBe(2);channelRequests.forEach(req=>req.flush([]));
    http.expectOne(`${base}/projects`).flush([]);
    http.expectOne(`${base}/jobs`).flush([]);
    expect(component.draft()).toBeNull();
  });
  it('does not alter the saved channel while changing effect assets in the draft',()=>{
    const channel={...structuredClone(draft),id:'misterios',revision:1,effect_assets:{jump:'first.wav'}};
    const component=fixture.componentInstance;
    component.edit(channel);
    component.removeEffect(component.draft()!, 'jump');
    expect(component.draft()?.effect_assets['jump']).toBeUndefined();
    expect(channel.effect_assets.jump).toBe('first.wav');
    expect(component.dirty()).toBe(true);
  });
  it('offers only available strategies and prevents incompatible defaults',()=>{
    const component=fixture.componentInstance;
    component.begin();
    expect(component.availableStrategies().map(s=>s.id)).toEqual(['direct_t2v']);
    component.newId='cosmos';
    component.draft()!.default_scene_duration=9;
    component.save();
    expect(component.error()).toContain('duración');
    http.expectNone(`${base}/channels`);
  });
  it('asks for a compatible generation format before saving',()=>{
    const component=fixture.componentInstance;
    component.begin();component.newId='cosmos';component.draft()!.generation_format='square';
    component.save();
    expect(component.step()).toBe(2);
    expect(component.error()).toContain('formato de generación compatible');
    http.expectNone(`${base}/channels`);
  });
  it('validates a draft without saving and clears the result after editing',()=>{
    const component=fixture.componentInstance;
    component.begin();component.newId='cosmos';component.validateDraft();
    const request=http.expectOne(`${base}/channels/validate`);
    expect(request.request.method).toBe('POST');
    request.flush({valid:true});
    expect(component.validation()).toContain('Aún no se ha guardado');
    expect(component.draft()).not.toBeNull();
    component.mark();
    expect(component.validation()).toBe('');
    http.expectNone(`${base}/channels`);
  });
  it('reuses an existing approved cover in the draft',()=>{
    const component=fixture.componentInstance;
    component.begin();
    const id='a'.repeat(64)+'.png';
    expect(component.assets().covers).toContain(id);
    component.setImageAsset(component.draft()!, 'cover', id);
    expect(component.draft()?.cover).toBe(id);
    expect(component.dirty()).toBe(true);
  });
  it('clears a reasoning level incompatible with the selected model',()=>{
    const component=fixture.componentInstance;
    component.begin();
    component.models.set([{provider:'openrouter',model:'first',reasoning_levels:['high']},
                          {provider:'openrouter',model:'second',reasoning_levels:['low']}]);
    const d=component.draft()!;
    d.llm_provider='openrouter';d.llm_model='second';d.llm_reasoning='high';
    component.modelChanged(d);
    expect(d.llm_reasoning).toBeNull();
    expect(component.dirty()).toBe(true);
  });
});
