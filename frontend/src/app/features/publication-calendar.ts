import { Component, EventEmitter, Input, OnChanges, Output } from '@angular/core';
import { Publication } from '../core/api';

interface CalendarEvent { item:Publication; at:string; kind:'local'|'remote'|'published'|'suggestion'|'reminder'; zone:string; }
interface CalendarDay { number:number|null; events:CalendarEvent[]; }

@Component({selector:'vf-publication-calendar',standalone:true,template:`
<section class="panel calendar" aria-label="Calendario de publicaciones">
 <div class="calendar-header"><div><h2>Calendario</h2><p class="muted-note">Cada fecha usa la zona horaria del canal. Las sugerencias aún no están programadas.</p></div>
 <div class="calendar-nav"><button class="subtle-button" type="button" (click)="move(-1)" aria-label="Mes anterior">‹</button><strong>{{monthName()}}</strong><button class="subtle-button" type="button" (click)="move(1)" aria-label="Mes siguiente">›</button></div></div>
 <div class="legend"><span>● Carga local</span><span>● Programada en plataforma</span><span>● Publicada</span><span>○ Recordatorio manual</span><span>○ Sugerencia</span></div>
 <div class="calendar-grid" role="grid" [attr.aria-label]="monthName()">
 @for(day of weekdays;track day){<div class="weekday" role="columnheader">{{day}}</div>}
 @for(day of days;track $index){<div class="calendar-day" role="gridcell" [class.empty-day]="day.number===null">
 @if(day.number){<span class="day-number">{{day.number}}</span>@for(event of day.events;track event.item.id + event.kind){<button class="event" [class.suggestion-event]="event.kind==='suggestion'" type="button" (click)="selected.emit(event.item)"><strong>{{event.item.metadata?.title || event.item.project_id}}</strong><small>{{label(event)}} · {{event.item.channel_id}}</small><small>{{time(event)}} · {{event.zone}}</small></button>}}
 </div>}
 </div>
 @if(!eventCount){<p class="muted-note no-events">No hay fechas registradas para este mes.</p>}
</section>`,styles:[`
.calendar{margin:18px 0}.calendar-header{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}.calendar-header h2{margin:0}.calendar-header p{margin:7px 0}.calendar-nav{display:flex;align-items:center;gap:9px;white-space:nowrap}.calendar-nav strong{text-transform:capitalize;min-width:125px;text-align:center}.calendar-nav button{padding:4px 12px;font-size:20px}.legend{display:flex;flex-wrap:wrap;gap:8px 16px;color:#a8c0b5;font-size:12px;margin:12px 0}.calendar-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));border-top:1px solid #283735;border-left:1px solid #283735}.weekday{text-align:center;padding:9px 0;color:#a9c8bb;font-size:12px;border-right:1px solid #283735;border-bottom:1px solid #283735}.calendar-day{min-width:0;min-height:94px;padding:7px;border-right:1px solid #283735;border-bottom:1px solid #283735;background:#101718}.empty-day{background:#0b1111}.day-number{font-size:12px;color:#b3c9bf}.event{display:grid;gap:3px;text-align:left;width:100%;margin-top:5px;padding:7px;color:#e3f9ed;background:#18352c;border:1px solid #3b7860;border-radius:7px;overflow-wrap:anywhere}.event:hover,.event:focus-visible{border-color:#92e5be}.event strong{font-size:12px}.event small{font-size:10px;color:#b1d3c2}.suggestion-event{background:#18211f;border-style:dashed;border-color:#526b61}.no-events{margin-bottom:0}@media(max-width:700px){.calendar-header{flex-direction:column}.calendar-day{min-height:58px;padding:3px}.event{padding:3px}.event small{display:none}.event strong{font-size:10px;word-break:break-word}.legend{font-size:11px}}
`]})
export class PublicationCalendarComponent implements OnChanges {
 @Input() items:Publication[]=[]; @Output() selected=new EventEmitter<Publication>();
 readonly weekdays=['L','M','X','J','V','S','D'];
 private now=new Date(); year=Number(new Intl.DateTimeFormat('en-CA',{timeZone:'America/Bogota',year:'numeric'}).format(this.now));
 month=Number(new Intl.DateTimeFormat('en-CA',{timeZone:'America/Bogota',month:'numeric'}).format(this.now))-1;
 days:CalendarDay[]=[];eventCount=0;
 ngOnChanges(){this.build();}
 move(delta:number){const next=new Date(Date.UTC(this.year,this.month+delta,1));this.year=next.getUTCFullYear();this.month=next.getUTCMonth();this.build();}
 monthName(){return new Intl.DateTimeFormat('es-CO',{month:'long',year:'numeric',timeZone:'UTC'}).format(new Date(Date.UTC(this.year,this.month,1)));}
 label(event:CalendarEvent){return ({local:'Carga local',remote:'Programada en plataforma',published:'Publicada',suggestion:'Sugerencia',reminder:'Recordatorio manual'} as const)[event.kind];}
 time(event:CalendarEvent){try{return new Intl.DateTimeFormat('es-CO',{hour:'numeric',minute:'2-digit',timeZone:event.zone}).format(new Date(event.at));}catch{return 'Hora no disponible';}}
 build(){
  const events:CalendarEvent[]=[];
  for(const item of this.items){
   let zone=item.recommendation_timezone||'America/Bogota';try{new Intl.DateTimeFormat('en',{timeZone:zone});}catch{zone='UTC';}
   const add=(at:string|null|undefined,kind:CalendarEvent['kind'])=>{if(at && !Number.isNaN(Date.parse(at)))events.push({item,at,kind,zone});};
   if(item.state==='published')add(item.published_at,'published');
   else if(item.state==='scheduled_remote')add(item.remote_scheduled_at,'remote');
   else if(item.local_scheduled_at && ['scheduled','running'].includes(item.local_schedule_state||''))add(item.local_scheduled_at,'local');
   else if(item.manual_reminder_at && item.state==='manual_action_required')add(item.manual_reminder_at,'reminder');
   else if(['pending_analysis','preparing','awaiting_authorization','awaiting_user_approval','manual_action_required'].includes(item.state))add(item.recommended_at,'suggestion');
  }
  const first=new Date(Date.UTC(this.year,this.month,1)),offset=(first.getUTCDay()+6)%7,count=new Date(Date.UTC(this.year,this.month+1,0)).getUTCDate();
  this.days=Array.from({length:offset},()=>({number:null,events:[]}));
  for(let day=1;day<=count;day++)this.days.push({number:day,events:[]});
  this.eventCount=0;
  for(const event of events.sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))){
   const parts=new Intl.DateTimeFormat('en-US',{timeZone:event.zone,year:'numeric',month:'numeric',day:'numeric'}).formatToParts(new Date(event.at));
   const part=(name:string)=>Number(parts.find(p=>p.type===name)?.value);
   if(part('year')===this.year && part('month')===this.month+1){this.days[offset+part('day')-1].events.push(event);this.eventCount++;}
  }
 }
}
