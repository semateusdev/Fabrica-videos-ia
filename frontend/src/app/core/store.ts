import { computed, inject } from '@angular/core';
import { signalStore, withState, withComputed, withMethods, patchState } from '@ngrx/signals';
import { forkJoin, of } from 'rxjs';
import { catchError } from 'rxjs/operators';
import { Api } from './api';
import { Channel, Job, Project } from './models';

type Progress = {stage?:string; scenes?:{id:number;status:string}[]};
type State = { online:boolean; loading:boolean; channels:Channel[]; projects:Project[]; jobs:Job[]; error:string; progress:Record<string,Progress> };
export const FactoryStore = signalStore({providedIn:'root'}, withState<State>({online:false,loading:true,channels:[],projects:[],jobs:[],error:'',progress:{}}),
  withComputed(s => ({ activeJobs:computed(() => s.jobs().filter(j => ['queued','running','cancellation_requested','interrupted'].includes(j.state))) })),
  withMethods((store, api=inject(Api)) => ({
    refresh() { forkJoin({channels:api.channels(), projects:api.projects(), jobs:api.jobs()}).subscribe({next:data => patchState(store,{...data,online:true,loading:false,error:''}),error:() => patchState(store,{online:false,loading:false,error:'No se pudo conectar con el motor local.'})}); },
    refreshJobs() { api.jobs().subscribe({next:jobs => patchState(store,{jobs,online:true}),error:() => patchState(store,{online:false})}); },
    refreshProjects() { api.projects().subscribe({next:projects => patchState(store,{projects}),error:() => patchState(store,{online:false})}); },
    ping() { api.health().subscribe({next:() => {if(!store.online()) this.refresh();}, error:() => patchState(store,{online:false})}); },
    progressEvent(id:string, event:import('./models').JobEvent) { const current=store.progress()[id]||{}; if(event.type==='stage') patchState(store,{progress:{...store.progress(),[id]:{...current,stage:String(event.data['stage'])}}}); if(event.type==='scene_progress'&&Array.isArray(event.data['scenes'])) patchState(store,{progress:{...store.progress(),[id]:{...current,scenes:event.data['scenes'] as {id:number;status:string}[]}}}); },
  })));
