import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap } from '@angular/router';
import { provideRouter } from '@angular/router';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { PublicationsComponent } from './publications';
import { Api, Publication, PublicationEvent } from '../core/api';
import { Subject } from 'rxjs';
import { vi } from 'vitest';

const BASE = 'http://127.0.0.1:8765/api/publishing';

function item(overrides: Partial<Publication> = {}): Publication {
  return {
    id: 'abc', channel_id: 'sample', project_id: 'project', platform: 'youtube', account_id: 'UC1',
    artifact_hash: 'a'.repeat(64), configuration_revision: 1, publication_revision: 1,
    state: 'awaiting_authorization', created_at: '2026-12-07T14:00:00Z', updated_at: '2026-12-07T14:00:00Z',
    metadata: { title: 'Tema', description: '', hashtags: [] }, metadata_revision: 1,
    recommended_at: '2026-12-07T15:00:00Z', recommendation_timezone: 'America/Bogota',
    rationale: 'cold start', analysis_state: 'done', ...overrides
  } as Publication;
}

function setup() {
  TestBed.configureTestingModule({ imports: [PublicationsComponent], providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([]), { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } }] });
  const events = new Subject<PublicationEvent>();
  vi.spyOn(TestBed.inject(Api), 'publicationEvents').mockReturnValue(events);
  const fixture = TestBed.createComponent(PublicationsComponent);
  const http = TestBed.inject(HttpTestingController);
  return { fixture, http, events };
}

function flushInitial(http: HttpTestingController, items: Publication[] = [], exports: unknown[] = []) {
  http.expectOne(`${BASE}/publications`).flush(items);
  http.expectOne(`${BASE}/pause`).flush({ global_paused: false, channel_paused: false });
  http.expectOne(`${BASE}/exports`).flush(exports);
  http.expectOne('http://127.0.0.1:8765/api/channels').flush([]);
}

describe('publications center', () => {
  it('loads publications and shows Spanish pending-authorization section', () => {
    const { fixture, http } = setup();
    flushInitial(http, [item()]);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Publicaciones');
    expect(fixture.nativeElement.textContent).toContain('Pendientes de autorizaci');
    http.verify();
  });

  it('saves an edited metadata revision with the expected revision', () => {
    const { fixture, http } = setup();
    const pub = item();
    flushInitial(http, [pub]);
    fixture.componentInstance.select(pub);
    fixture.detectChanges();
    http.expectOne(`${BASE}/publications/abc/youtube-attempt`).flush({ attempt: null, history: [] });
    http.expectOne(`${BASE}/accounts?channel=sample`).flush({youtube:{items:[{account_id:'UC1',name:'Canal',usable:true}],channel_account_id:'UC1'},facebook:{items:[],channel_account_id:null},tiktok:{items:[],channel_account_id:null}});
    http.expectOne('http://127.0.0.1:8765/api/integrations/youtube').flush({ configured: true, revision: 1, accounts: [{ channel_id: 'UC1', channel_name: 'Canal', scopes: [], state: 'connected', verified_at: '', metrics_enabled: false }] });
    fixture.componentInstance.title = 'Tema revisado';
    fixture.componentInstance.hashtags = '#historia';
    fixture.componentInstance.save();
    const request = http.expectOne(`${BASE}/publications/abc/metadata`);
    expect(request.request.body.expected_revision).toBe(1);
    expect(request.request.body.hashtags).toEqual(['#historia']);
    request.flush({ ...pub, metadata: { title: 'Tema revisado', description: '', hashtags: ['#historia'] }, metadata_revision: 2 });
    expect(fixture.componentInstance.selected()?.metadata_revision).toBe(2);
    http.verify();
  });

  it('opens a confirmation dialog before authorizing and calls authorize', () => {
    const { fixture, http } = setup();
    const pub = item();
    flushInitial(http, [pub]);
    fixture.componentInstance.select(pub);
    fixture.detectChanges();
    http.expectOne(`${BASE}/publications/abc/youtube-attempt`).flush({ attempt: null, history: [] });
    http.expectOne(`${BASE}/accounts?channel=sample`).flush({youtube:{items:[{account_id:'UC1',name:'Canal',usable:true}],channel_account_id:'UC1'},facebook:{items:[],channel_account_id:null},tiktok:{items:[],channel_account_id:null}});
    http.expectOne('http://127.0.0.1:8765/api/integrations/youtube').flush({ configured: true, revision: 1, accounts: [{ channel_id: 'UC1', channel_name: 'Canal', scopes: [], state: 'connected', verified_at: '', metrics_enabled: false }] });
    expect(fixture.componentInstance.canAuthorize(pub)).toBe(true);
    fixture.componentInstance.ask('authorize', pub);
    expect(fixture.componentInstance.pending()?.kind).toBe('authorize');
    fixture.componentInstance.confirm();
    const request = http.expectOne(`${BASE}/publications/abc/authorize`);
    expect(request.request.body.confirmed).toBe(true);
    expect(request.request.body.schedule_intent).toBe('auth');
    request.flush({ ...pub, authorized: true });
    http.expectOne(`${BASE}/publications`).flush([pub]);
    http.expectOne(`${BASE}/exports`).flush([]);
    expect(fixture.componentInstance.pending()).toBeNull();
    http.verify();
  });

  it('links a destination account and warns that authorization is invalidated', () => {
    const { fixture, http } = setup();
    const pub = item({ account_id: null, destination_name: null });
    flushInitial(http, [pub]);
    fixture.componentInstance.select(pub);
    fixture.detectChanges();
    http.expectOne(`${BASE}/publications/abc/youtube-attempt`).flush({ attempt: null, history: [] });
    http.expectOne(`${BASE}/accounts?channel=sample`).flush({youtube:{items:[{account_id:'UC2',name:'Canal dos',usable:true}],channel_account_id:null},facebook:{items:[],channel_account_id:null},tiktok:{items:[],channel_account_id:null}});
    http.expectOne('http://127.0.0.1:8765/api/integrations/youtube').flush({ configured: true, revision: 1, accounts: [] });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Cuenta de destino');
    fixture.componentInstance.accountChoice = 'UC2';
    fixture.componentInstance.assignAccount();
    const request = http.expectOne(`${BASE}/publications/abc/account`);
    expect(request.request.method).toBe('PUT');
    expect(request.request.body).toEqual({ account_id: 'UC2', confirmed: true });
    request.flush({ ...pub, account_id: 'UC2', destination_name: 'Canal dos', authorized: false, authorized_at: null, state_label: 'Falta autorizaci?n' });
    http.expectOne(`${BASE}/accounts?channel=sample`).flush({youtube:{items:[{account_id:'UC2',name:'Canal dos',usable:true}],channel_account_id:'UC2'},facebook:{items:[],channel_account_id:null},tiktok:{items:[],channel_account_id:null}});
    expect(fixture.componentInstance.selected()?.account_id).toBe('UC2');
    expect(fixture.componentInstance.message()).toContain('Autoriza de nuevo');
    http.verify();
  });

  it('prepares only platforms that are ready for a completed export', () => {
    const { fixture, http } = setup();
    const exported = {
      channel_id: 'sample', project_id: 'project', title: 'Video', artifact_path: 'final/v.mp4', updated: 1, created_at: null,
      destinations: {
        youtube: { platform: 'youtube', label: 'YouTube', ready: true, enabled: true, preparable: true, account_id: 'UC1', reason: null },
        facebook: { platform: 'facebook', label: 'Facebook', ready: false, enabled: true, preparable: false, account_id: null, reason: 'Falta cuenta' },
        tiktok: { platform: 'tiktok', label: 'TikTok', ready: false, enabled: true, preparable: true, account_id: null, reason: 'Manual' }
      }
    };
    flushInitial(http, [], [exported]);
    fixture.componentInstance.section.set('ready');
    fixture.detectChanges();
    fixture.componentInstance.startPrepare(exported as never);
    expect(fixture.componentInstance.preparePlatforms()).toEqual(['youtube', 'tiktok']);
    fixture.componentInstance.prepare();
    const request = http.expectOne(`${BASE}/publications/prepare`);
    expect(request.request.body.platforms).toEqual(['youtube', 'tiktok']);
    request.flush([item()]);
    http.expectOne(`${BASE}/publications`).flush([item()]);
    http.expectOne(`${BASE}/exports`).flush([exported]);
    http.expectOne(`${BASE}/accounts?channel=sample`).flush({youtube:{items:[{account_id:'UC1',name:'Canal',usable:true}],channel_account_id:'UC1'},facebook:{items:[],channel_account_id:null},tiktok:{items:[],channel_account_id:null}});
    http.verify();
  });
});
