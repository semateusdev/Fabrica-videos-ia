import { Injectable, effect, inject } from '@angular/core';
import { Subscription } from 'rxjs';
import { Api } from './api';
import { FactoryStore } from './store';
@Injectable({providedIn:'root'})
export class Monitor {
 private api=inject(Api); private store=inject(FactoryStore); private subscriptions=new Map<string,Subscription>();
 constructor(){effect(()=>{const jobs=this.store.activeJobs(); const ids=new Set(jobs.filter(j=>j.state!=='interrupted').map(j=>j.id));
   for(const [id,sub] of this.subscriptions) if(!ids.has(id)){sub.unsubscribe();this.subscriptions.delete(id);}
   for(const id of ids) if(!this.subscriptions.has(id)) this.subscriptions.set(id,this.api.events(id).subscribe(event=>{
     this.store.progressEvent(id,event);
     if(event.type==='state'){this.store.refreshJobs(); if(['completed','failed','cancelled'].includes(String(event.data['state'])))this.store.refreshProjects();}
   }));
 });}
}
