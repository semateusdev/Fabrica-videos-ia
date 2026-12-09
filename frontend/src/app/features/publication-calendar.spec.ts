import { TestBed } from '@angular/core/testing';
import { Publication } from '../core/api';
import { PublicationCalendarComponent } from './publication-calendar';

describe('publication calendar',()=>{
 it('shows persisted schedules and clearly distinguishes suggestions in the channel timezone',()=>{
  const fixture=TestBed.configureTestingModule({imports:[PublicationCalendarComponent]}).createComponent(PublicationCalendarComponent);
  const base={channel_id:'dynamic',project_id:'video',platform:'youtube',account_id:null,artifact_hash:'a',configuration_revision:1,publication_revision:1,created_at:'',updated_at:'',metadata:{title:'Tema',description:'',hashtags:[]},metadata_revision:1,recommendation_timezone:'America/Bogota',rationale:null};
  const scheduled={...base,id:'s',state:'scheduled_local',recommended_at:'2026-12-03T12:00:00Z',local_scheduled_at:'2026-12-02T02:00:00Z',local_schedule_state:'scheduled'} as Publication;
  const suggested={...base,id:'p',state:'awaiting_user_approval',recommended_at:'2026-12-03T16:00:00Z'} as Publication;
  const confirmed={...base,id:'r',state:'scheduled_remote',recommended_at:null,remote_scheduled_at:'2026-12-04T16:00:00Z'} as Publication;
  const reminder={...base,id:'t',platform:'tiktok',state:'manual_action_required',recommended_at:null,manual_reminder_at:'2026-12-05T16:00:00Z'} as Publication;
  const c=fixture.componentInstance;c.year=2026;c.month=11;fixture.componentRef.setInput('items',[scheduled,suggested,confirmed,reminder]);fixture.detectChanges();
  expect(c.days.find(d=>d.number===1)?.events[0].kind).toBe('local');
  expect(c.days.find(d=>d.number===3)?.events[0].kind).toBe('suggestion');
  expect(c.days.find(d=>d.number===4)?.events[0].kind).toBe('remote');
  expect(c.days.find(d=>d.number===5)?.events[0].kind).toBe('reminder');
  expect(c.eventCount).toBe(4);let selected:Publication|undefined;c.selected.subscribe(item=>selected=item);
  fixture.nativeElement.querySelector('.event').click();expect(selected?.id).toBe('s');
  c.move(1);expect(c.eventCount).toBe(0);
 });
});
