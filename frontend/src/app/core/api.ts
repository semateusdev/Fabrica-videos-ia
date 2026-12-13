import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, retry, timer } from 'rxjs';
import { webSocket } from 'rxjs/webSocket';
import { Artifact, Channel, ChannelDraft, ChannelModelOption, ChannelTemplate, Details, Job, JobEvent, Project, Services, StrategyCapability } from './models';

export interface RecoveryAudioSummary { status?:string; scene_id?:number; duration?:number; available?:number; speed?:number; mode?:string; }
export interface RecoverySummary { audio?:RecoveryAudioSummary; delivery_manifest?:string; research_report?:string; recovery_backups?:number; }
export interface ProjectDeletionResult { deleted:{channel:string;project:string}[]; failed:{channel:string;project:string;reason:string}[]; }
export type ChannelAssetKind = 'covers'|'references'|'watermarks'|'sounds';
export type YouTubeAuthorizationMode = 'read'|'publish'|'manage';
export interface TelegramStatus { configured:boolean; recipient_verified:boolean; bot_id?:string; bot_name?:string; username?:string; recipient_name?:string|null; }
export interface YouTubeStatus { configured:boolean; revision:number; authorization:string; accounts:{channel_id:string;channel_name:string;state:string;scopes:string[];verified_at:string;metrics_enabled?:boolean}[]; }
export interface FacebookPage {page_id:string;page_name:string;state:string;scopes:string[];tasks:string[];verified_at:string;connection_method:'oauth'|'page_token';app_id:string|null;application_name:string|null;token_type:string|null;token_expires_at:string|null;data_access_expires_at:string|null;token_expiration:'valid'|'expiring'|'expired'|'unknown';data_access_expiration:'valid'|'expiring'|'expired'|'unknown';permission_state:string;publishing_ready:boolean;has_page_token:boolean;last_checked_at:string|null;last_check_error:string|null;next_check_at:string|null;check_failures:number;connection_alert:string|null;}
export interface FacebookStatus {configured:boolean;revision:number;redirect_uri:string|null;oauth_configured?:boolean;direct_app_ids?:string[];pages:FacebookPage[];}
export type TikTokEnvironment = 'sandbox'|'production';
export interface TikTokCapabilities {manual_publishing:boolean;account_information:boolean;profile:boolean;statistics:boolean;published_videos:boolean;inbox_upload:boolean;}
export interface TikTokAccount {open_id:string;environment:TikTokEnvironment;display_name:string;avatar_url:string;state:string;token_state:string;scopes:string[];missing_scopes:string[];upload_ready:boolean;verified_at:string;access_expires_at:string|null;refresh_expires_at:string|null;last_display_at:string|null;profile:Record<string,string|boolean>;statistics:Record<string,number>;capabilities:TikTokCapabilities;}
export interface TikTokEnvironmentStatus {environment:TikTokEnvironment;configured:boolean;revision:number;redirect_uri:string|null;default_redirect_uri:string;scopes:string[];supported_scopes:string[];}
export interface TikTokStatus {configured:boolean;environment:TikTokEnvironment;revision:number;redirect_uri:string|null;environments:Record<TikTokEnvironment,TikTokEnvironmentStatus>;accounts:TikTokAccount[];validation?:{ok:boolean;reason:string|null};}
export interface TikTokAccountDetails {account:TikTokAccount;display_available:boolean;reason:string|null;}
export interface TikTokVideo {id?:string;title?:string;video_description?:string;duration?:number;cover_image_url?:string;share_url?:string;create_time?:number;view_count?:number;like_count?:number;comment_count?:number;share_count?:number;}
export interface TikTokVideos {available:boolean;reason:string|null;videos:TikTokVideo[];cursor:number;has_more:boolean;}
export type PublicationMode = 'MANUAL'|'APPROVAL_REQUIRED'|'AUTOMATIC';
export type PublicationPlatform = 'youtube'|'facebook'|'tiktok';
export interface PublishingSettings { revision:number; enabled:boolean; timezone:string; days:number[]; window_start:number; window_end:number; minimum_interval_hours:number; maximum_daily_posts:number; horizon_days:number; missed_policy:'manual'|'recalculate'|'grace'; grace_minutes?:number; manual_reminders?:boolean; publishing_language?:string; target_countries?:string[]; metadata_instructions?:Record<'youtube'|'facebook'|'tiktok',string>; youtube_auto_category?:string; youtube_auto_synthetic?:boolean|null; facebook_auto_synthetic?:boolean|null; agent_mode?:'local'|'off'; remote_fallback_enabled?:boolean; remote_fallback_project_limit?:number; audience_classification?:'unset'|'made_for_kids'|'not_made_for_kids'; platforms:Record<'youtube'|'facebook'|'tiktok',{enabled:boolean;automatic:boolean;mode?:PublicationMode;account_id:string|null}>; }
export interface MediaReport { artifact_hash:string; checked_at:string; assessment:string; platform_confirmed:boolean; observed:{bytes:number;duration_seconds:number|null;width:number|null;height:number|null;frame_rate:number|null;video_codec:string|null;audio_codec:string|null}; checks:{code:string;status:'pass'|'fail'|'unknown';message:string}[]; }
export interface YouTubeAttempt {id:string;publication_id:string;account_id:string;artifact_hash:string;metadata_revision:number;total_bytes:number;offset:number;remote_id:string|null;state:string;public_url:string|null;last_reconciled_at:string|null;error_code:string|null;native_publish_at?:string|null;}
export interface YouTubeAutomaticPlan {basis:string|null;sample_size:number|null;measured_from:string|null;measured_to:string|null;}
export interface LocalSchedule {attempt_id:string;publication_id:string;scheduled_at:string;state:string;reason:string|null;}
export interface YouTubeApproval {account_id:string;artifact_hash:string;metadata_revision:number;configuration_revision:number;category_id:string;privacy:'private'|'unlisted'|'public';made_for_kids:boolean;contains_synthetic_media:boolean;publish_at?:string|null;confirmed:boolean;}
export interface FacebookAttempt {id:string;publication_id:string;account_id:string;artifact_hash:string;metadata_revision:number;configuration_revision:number;total_bytes:number;offset:number;video_id:string|null;state:string;unknown_phase:string|null;}
export interface FacebookApproval {account_id:string;artifact_hash:string;metadata_revision:number;configuration_revision:number;is_ai_generated:boolean;video_state:'PUBLISHED'|'SCHEDULED'|'DRAFT';scheduled_publish_time:string|null;confirmed:boolean;}
export interface TikTokAttempt {id:string;publication_id:string;account_id:string;artifact_hash:string;metadata_revision:number;configuration_revision:number;total_bytes:number;chunk_size:number;total_chunks:number;offset:number;publish_id:string|null;state:string;fail_reason:string|null;created_at:string;updated_at:string;}
export interface Publication { id:string; channel_id:string; project_id:string; platform:PublicationPlatform|string; account_id:string|null; artifact_hash:string; configuration_revision:number; publication_revision:number; state:string; created_at:string; updated_at:string; metadata:{title:string;description:string;hashtags:string[]}|null; metadata_revision:number; recommended_at:string|null; recommendation_timezone:string|null; rationale:string|null; media_report?:MediaReport|null; analysis_state?:string; metadata_source?:string; published_at?:string|null; public_url?:string|null; remote_id?:string|null; remote_scheduled_at?:string|null; local_scheduled_at?:string|null; local_schedule_state?:string|null; manual_reminder_at?:string|null; authorization_source?:string|null; authorized_at?:string|null; blocked_reason?:string|null; last_error?:string|null; destination_name?:string|null; authorized?:boolean; state_label?:string; platform_label?:string; available_actions?:string[]; }
export interface PublicationDestination {platform:PublicationPlatform;label:string;ready:boolean;enabled:boolean;preparable:boolean;account_id:string|null;reason:string|null;}
export interface PublicationAccount {account_id:string;name:string;usable:boolean;reason?:string|null;environment?:'sandbox'|'production';upload_ready?:boolean;}
export type PublicationAccounts = Record<PublicationPlatform,{items:PublicationAccount[];channel_account_id?:string|null}>;
export type PublicationDestinations = Record<PublicationPlatform,PublicationDestination>;
export interface PublicationExport {channel_id:string;project_id:string;title:string;artifact_path:string;updated:number;created_at:string|null;destinations?:PublicationDestinations;}
export interface PublicationEvent {type:'snapshot'|'publication_state';id:number;publication_id?:string;state?:string;}

@Injectable({providedIn:'root'})
export class Api {
  private http = inject(HttpClient);
  readonly base = `http://${location.hostname === 'localhost' ? '127.0.0.1' : location.hostname}:8765/api`;
  health() { return this.http.get<{status:string}>(`${this.base}/health`); }
  telegramStatus() { return this.http.get<TelegramStatus>(`${this.base}/integrations/telegram`); }
  youtubeStatus() { return this.http.get<YouTubeStatus>(`${this.base}/integrations/youtube`); }
  youtubeCredentials(client_id:string,client_secret:string) { return this.http.put<{configured:boolean;revision:number}>(`${this.base}/integrations/youtube/credentials`,{client_id,client_secret}); }
  youtubeAuthorize(mode:YouTubeAuthorizationMode) { const body={...(mode==='publish'?{upload:true}:{}),...(mode==='manage'?{upload:true,manage:true}:{})};return this.http.post<{authorization_url:string;expires_in:number}>(`${this.base}/integrations/youtube/authorize`,body); }
  youtubeAccount(id:string,action:'validate'|'disconnect') { return this.http.post<unknown>(`${this.base}/integrations/youtube/accounts/${encodeURIComponent(id)}/${action}`,{}); }
  youtubeMetricsConsent(id:string,enabled:boolean) { return this.http.put<{enabled:boolean}>(`${this.base}/integrations/youtube/accounts/${encodeURIComponent(id)}/metrics-consent`,{enabled}); }
  facebookStatus() { return this.http.get<FacebookStatus>(`${this.base}/integrations/facebook`); }
  tiktokStatus() { return this.http.get<TikTokStatus>(`${this.base}/integrations/tiktok`); }
  tiktokCredentials(environment:TikTokEnvironment,client_key:string,client_secret:string,redirect_uri:string,scopes:string[]) { return this.http.put<{configured:boolean;environment:TikTokEnvironment;revision:number;redirect_uri:string;scopes:string[]}>(`${this.base}/integrations/tiktok/credentials`,{environment,client_key,client_secret,redirect_uri,scopes}); }
  tiktokAuthorize(environment:TikTokEnvironment) { return this.http.post<{authorization_url:string;expires_in:number;environment:TikTokEnvironment;redirect_uri:string;scopes:string[]}>(`${this.base}/integrations/tiktok/authorize`,{environment}); }
  tiktokCallback(callback_url:string) { return this.http.post<TikTokStatus>(`${this.base}/integrations/tiktok/callback`,{callback_url}); }
  tiktokAccount(open_id:string,action:'validate'|'disconnect',environment:TikTokEnvironment) { return this.http.post<TikTokStatus|{disconnected:boolean;revocation:string}>(`${this.base}/integrations/tiktok/accounts/${encodeURIComponent(open_id)}/${action}?environment=${encodeURIComponent(environment)}`,{}); }
  tiktokAccountDetails(open_id:string,environment:TikTokEnvironment) { return this.http.get<TikTokAccountDetails>(`${this.base}/integrations/tiktok/accounts/${encodeURIComponent(open_id)}?environment=${encodeURIComponent(environment)}`); }
  tiktokVideos(open_id:string,environment:TikTokEnvironment,cursor=0) { return this.http.get<TikTokVideos>(`${this.base}/integrations/tiktok/accounts/${encodeURIComponent(open_id)}/videos?environment=${encodeURIComponent(environment)}&cursor=${cursor}`); }
  facebookCredentials(app_id:string,app_secret:string,redirect_uri:string) { return this.http.put(`${this.base}/integrations/facebook/credentials`,{app_id,app_secret,redirect_uri}); }
  facebookAuthorize() { return this.http.post<{authorization_url:string;expires_in:number}>(`${this.base}/integrations/facebook/authorize`,{}); }
  facebookCallback(callback_url:string) { return this.http.post<FacebookStatus>(`${this.base}/integrations/facebook/callback`,{callback_url}); }
  facebookPageToken(page_access_token:string,app_id?:string|null,app_secret?:string|null,expected_page_id?:string|null) { return this.http.post<FacebookStatus>(`${this.base}/integrations/facebook/page-token`,{page_access_token,...(app_id?{app_id}:{}),...(app_secret?{app_secret}:{}),...(expected_page_id?{expected_page_id}:{})}); }
  facebookPage(id:string,action:'validate'|'disconnect') { return this.http.post(`${this.base}/integrations/facebook/pages/${encodeURIComponent(id)}/${action}`,{}); }
  publishingSettings(channel:string) { return this.http.get<PublishingSettings>(`${this.base}/publishing/channels/${encodeURIComponent(channel)}/settings`); }
  savePublishingSettings(channel:string,revision:number,settings:Omit<PublishingSettings,'revision'>,automatic_consent=false,facebook_automatic_consent=false,remote_fallback_consent=false) { return this.http.put<PublishingSettings>(`${this.base}/publishing/channels/${encodeURIComponent(channel)}/settings`,{expected_revision:revision,settings,automatic_consent,facebook_automatic_consent,remote_fallback_consent}); }
  publications(filters:{channel?:string;platform?:string;account?:string;state?:string;from?:string;to?:string}={}) {
    const params:Record<string,string>={};
    if(filters.channel)params['channel']=filters.channel;
    if(filters.platform)params['platform']=filters.platform;
    if(filters.account)params['account_id']=filters.account;
    if(filters.state)params['state']=filters.state;
    if(filters.from)params['date_from']=filters.from;
    if(filters.to)params['date_to']=filters.to;
    return this.http.get<Publication[]>(`${this.base}/publishing/publications`,{params});
  }
  publicationExports(channel?:string) { return this.http.get<PublicationExport[]>(`${this.base}/publishing/exports`,{params:channel?{channel}:{}}); }
  channelDestinations(channel:string) { return this.http.get<PublicationDestinations>(`${this.base}/publishing/channels/${encodeURIComponent(channel)}/destinations`); }
  publishingAccounts(channel?:string) { return this.http.get<PublicationAccounts>(`${this.base}/publishing/accounts`,{params:channel?{channel}:{}}); }
  assignPublicationAccount(id:string,account_id:string) { return this.http.put<Publication>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/account`,{account_id,confirmed:true}); }
  preparePublications(body:{channel_id:string;project_id:string;platforms:PublicationPlatform[];title?:string}) { return this.http.post<Publication[]>(`${this.base}/publishing/publications/prepare`,body); }
  authorizePublication(id:string,body:{confirmed:boolean;visibility?:'public'|'unlisted'|'private'|null;schedule_intent?:'now'|'auth'|'postpone'|'custom'|null}) { return this.http.post<Publication>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/authorize`,body); }
  publishPublicationNow(id:string) { return this.http.post<{attempt:string;state?:string}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/publish-now`,{confirmed:true}); }
  schedulePublicationAt(id:string,scheduled_at:string) { return this.http.post<{attempt:string;scheduled_at:string}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/schedule`,{scheduled_at,confirmed:true}); }
  startTikTokPublication(id:string) { return this.http.post<{attempt:string;requires_user_completion:boolean;message:string}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/tiktok-start`,{confirmed:true}); }
  cancelPublication(id:string) { return this.http.post<Publication>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/cancel-publication`,{}); }
  retryPublication(id:string) { return this.http.post<Publication>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/retry-publication`,{confirmed:true}); }
  sendTelegramProposal(id:string) { return this.http.post<{token:string;message_id:number|null}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/telegram-proposal`,{}); }
  sendTelegramVideo(id:string) { return this.http.post<{kind:'video';message_id:number}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/telegram-video`,{}); }
  sendTelegramText(id:string) { return this.http.post<{kind:'text';message_ids:number[]}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/telegram-text`,{}); }
  publicationEvents():Observable<PublicationEvent> {
    let cursor:number|null=null;
    return new Observable<PublicationEvent>(subscriber=>{
      let stopped=false;let socket:ReturnType<typeof webSocket<PublicationEvent>>|undefined;let reconnect:ReturnType<typeof setTimeout>;
      const connect=()=>{const query=cursor===null?'':`?after_id=${cursor}`;socket=webSocket<PublicationEvent>(`${this.base.replace(/^http/,'ws')}/publishing/events${query}`);
        socket.subscribe({next:event=>{if(Number.isInteger(event.id))cursor=Math.max(cursor??0,event.id);subscriber.next(event);},
          error:()=>{if(!stopped)reconnect=setTimeout(connect,3000);},complete:()=>{if(!stopped)reconnect=setTimeout(connect,3000);}});};
      connect();return()=>{stopped=true;clearTimeout(reconnect);socket?.complete();};
    });
  }
  publicationMedia(id:string) { return `${this.base}/publishing/publications/${encodeURIComponent(id)}/media`; }
  publicationDownload(id:string) { return `${this.base}/publishing/publications/${encodeURIComponent(id)}/download`; }
  setManualReminder(id:string,due_at:string) { return this.http.put(`${this.base}/publishing/publications/${encodeURIComponent(id)}/manual-reminder`,{due_at}); }
  cancelManualReminder(id:string) { return this.http.post(`${this.base}/publishing/publications/${encodeURIComponent(id)}/manual-reminder/cancel`,{}); }
  manualMediaStatus(id:string) { return this.http.get<{inspection:{state:string;attempts:number;updated_at:string;reason:string|null;derivative?:{state:string;artifact_hash:string|null;source_hash:string;report:MediaReport|null}|null}|null}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/manual-media`); }
  publicationDerivative(id:string) { return `${this.base}/publishing/publications/${encodeURIComponent(id)}/download-derivative`; }
  updatePublicationMetadata(id:string,body:{expected_revision:number;title:string;description:string;hashtags:string[]}) { return this.http.put<Publication>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/metadata`,body); }
  validatePublicationMedia(id:string) { return this.http.post<MediaReport>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/validate-media`,{}); }
  youtubeAttempt(id:string) { return this.http.get<{attempt:YouTubeAttempt|null;history:{from_state:string|null;to_state:string;occurred_at:string}[];monitor?:{state:string;next_check_at:string;checks:number;failures:number;reason:string|null}|null;automatic?:YouTubeAutomaticPlan|null}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/youtube-attempt`); }
  approveYouTube(id:string,body:YouTubeApproval) { return this.http.post<YouTubeAttempt>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/youtube-approval`,body); }
  youtubeAttemptAction(id:string,action:'start'|'send-next'|'reconcile'|'check-publication') { return this.http.post<YouTubeAttempt>(`${this.base}/publishing/youtube-attempts/${encodeURIComponent(id)}/${action}`,{}); }
  facebookAttempt(id:string) { return this.http.get<{attempt:FacebookAttempt|null;monitor?:{state:string;next_check_at:string;checks:number;failures:number;reason:string|null}|null;automatic?:{state:string;mode:string|null;publish_at:string|null;next_at:string|null;reason:string|null}|null}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/facebook-attempt`); }
  cancelFacebookAutomatic(id:string) { return this.http.post(`${this.base}/publishing/publications/${encodeURIComponent(id)}/facebook-automatic/cancel`,{}); }
  approveFacebook(id:string,body:FacebookApproval) { return this.http.post<FacebookAttempt>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/facebook-approval`,body); }
  facebookAttemptAction(id:string,action:'start'|'upload'|'finish'|'reconcile') { return this.http.post<FacebookAttempt>(`${this.base}/publishing/facebook-attempts/${encodeURIComponent(id)}/${action}`,{}); }
  tiktokAttempt(id:string) { return this.http.get<{attempt:TikTokAttempt|null;history:{from_state:string|null;to_state:string;reason:string|null;occurred_at:string}[]}>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/tiktok-attempt`); }
  approveTikTok(id:string,body:{account_id:string;artifact_hash:string;metadata_revision:number;configuration_revision:number;confirmed:boolean}) { return this.http.post<TikTokAttempt>(`${this.base}/publishing/publications/${encodeURIComponent(id)}/tiktok-approval`,body); }
  tiktokAttemptAction(id:string,action:'start'|'send-next'|'check-status'|'cancel') { return this.http.post<TikTokAttempt>(`${this.base}/publishing/tiktok-attempts/${encodeURIComponent(id)}/${action}`,{}); }
  youtubeSchedule(id:string) { return this.http.get<{schedule:LocalSchedule|null}>(`${this.base}/publishing/youtube-attempts/${encodeURIComponent(id)}/schedule`); }
  setYouTubeSchedule(id:string,scheduled_at:string) { return this.http.put<LocalSchedule>(`${this.base}/publishing/youtube-attempts/${encodeURIComponent(id)}/schedule`,{scheduled_at,confirmed:true}); }
  cancelYouTubeSchedule(id:string) { return this.http.post<LocalSchedule>(`${this.base}/publishing/youtube-attempts/${encodeURIComponent(id)}/schedule/cancel`,{}); }
  changeYouTubeRemoteSchedule(id:string,expected_at:string,new_at:string|null) { return this.http.put<YouTubeAttempt>(`${this.base}/publishing/youtube-attempts/${encodeURIComponent(id)}/remote-schedule`,{expected_at,new_at,confirmed:true}); }
  publishingPause(channel?:string) { return this.http.get<{global_paused:boolean;channel_paused:boolean}>(`${this.base}/publishing/${channel?'channels/'+encodeURIComponent(channel)+'/':''}pause`); }
  setPublishingPause(paused:boolean,channel?:string) { return this.http.put<{global_paused:boolean;channel_paused:boolean}>(`${this.base}/publishing/${channel?'channels/'+encodeURIComponent(channel)+'/':''}pause`,{paused}); }
  telegramCredential(token:string) { return this.http.put<TelegramStatus>(`${this.base}/integrations/telegram/credential`, {token}); }
  telegramPairing() { return this.http.post<{code:string;expires_at:string;username:string}>(`${this.base}/integrations/telegram/pairing`, {}); }
  telegramDiscover() { return this.http.post<{candidate:{id:string;name:string}|null;ambiguous:boolean}>(`${this.base}/integrations/telegram/discover`, {}); }
  telegramConfirm(chat_id:string) { return this.http.post<TelegramStatus>(`${this.base}/integrations/telegram/confirm`, {chat_id}); }
  telegramAction(action:'test-connection'|'test-message'|'disconnect') { return this.http.post<unknown>(`${this.base}/integrations/telegram/${action}`, {}); }
  notificationPreferences() { return this.http.get<{telegram_enabled:boolean}>(`${this.base}/publishing/notification-preferences`); }
  setNotificationPreferences(telegram_enabled:boolean) { return this.http.put<{telegram_enabled:boolean}>(`${this.base}/publishing/notification-preferences`, {telegram_enabled}); }
  notifications() { return this.http.get<{id:string;channel_name:string;video_title:string;platform:string;message:string;created_at:string;telegram_state:string|null}[]>(`${this.base}/publishing/notifications`); }
  services() { return this.http.get<Services>(`${this.base}/services`); }
  startComfy() { return this.http.post<{status:'available'|'starting'}>(`${this.base}/services/comfyui/start`, {}); }
  channels() { return this.http.get<Channel[]>(`${this.base}/channels`); }
  channel(id:string) { return this.http.get<Channel>(`${this.base}/channels/${encodeURIComponent(id)}`); }
  channelTemplates() { return this.http.get<ChannelTemplate[]>(`${this.base}/channel-templates`); }
  productionStrategies() { return this.http.get<StrategyCapability[]>(`${this.base}/production-strategies`); }
  channelAssets(kind:ChannelAssetKind, after?:string) { return this.http.get<{items:string[];next_cursor:string|null}>(`${this.base}/channel-assets/${kind}`, {params:after?{after}: {}}); }
  channelModels() { return this.http.get<{models:ChannelModelOption[]}>(`${this.base}/llm-options`); }
  uploadCover(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/covers`, file, {headers:{'Content-Type':file.type}}); }
  uploadReference(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/references`, file, {headers:{'Content-Type':file.type}}); }
  uploadWatermark(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/watermarks`, file, {headers:{'Content-Type':file.type}}); }
  uploadSound(file:File) { return this.http.post<{id:string}>(`${this.base}/channel-assets/sounds`, file, {headers:{'Content-Type':file.type||'application/octet-stream'}}); }
  cover(id:string) { return `${this.base}/channel-assets/covers/${encodeURIComponent(id)}`; }
  reference(id:string) { return `${this.base}/channel-assets/references/${encodeURIComponent(id)}`; }
  watermark(id:string) { return `${this.base}/channel-assets/watermarks/${encodeURIComponent(id)}`; }
  sound(id:string) { return `${this.base}/channel-assets/sounds/${encodeURIComponent(id)}`; }
  createChannel(id:string, draft:ChannelDraft) { return this.http.post<Channel>(`${this.base}/channels`, {...draft,id}); }
  validateNewChannel(id:string, draft:ChannelDraft) { return this.http.post<{valid:boolean}>(`${this.base}/channels/validate`, {...draft,id}); }
  validateChannel(id:string, revision:number, draft:ChannelDraft) { return this.http.post<{valid:boolean}>(`${this.base}/channels/${encodeURIComponent(id)}/validate`, {...draft,revision}); }
  updateChannel(id:string, revision:number, draft:ChannelDraft) { return this.http.put<Channel>(`${this.base}/channels/${encodeURIComponent(id)}`, {...draft,revision}); }
  duplicateChannel(id:string, newId:string, name:string) { return this.http.post<Channel>(`${this.base}/channels/${encodeURIComponent(id)}/duplicate`, {id:newId,name}); }
  archiveChannel(id:string, revision:number, archive:boolean) { return this.http.post<Channel>(`${this.base}/channels/${encodeURIComponent(id)}/${archive?'archive':'restore'}`, {revision}); }
  projects() { return this.http.get<Project[]>(`${this.base}/projects`); }
  deleteProjects(projects:{channel:string;project:string}[]) { return this.http.post<ProjectDeletionResult>(`${this.base}/projects/delete`, {projects}); }
  createVersion(channel:string, project:string, mode:'full'|'scenes', scenes:number[]) {
    return this.http.post<Job>(`${this.base}/projects/version`, {channel,project,mode,scenes:mode==='scenes'?scenes:[]});
  }
  details(channel:string, project:string) { return this.http.get<Details>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}`); }
  artifacts(channel:string, project:string) { return this.http.get<Artifact[]>(`${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/artifacts`); }
  media(channel:string, project:string, path:string) { return `${this.base}/projects/${encodeURIComponent(channel)}/${encodeURIComponent(project)}/media/${path.split('/').map(encodeURIComponent).join('/')}`; }
  jobs() { return this.http.get<Job[]>(`${this.base}/jobs`); }
  job(id:string) { return this.http.get<Job>(`${this.base}/jobs/${id}`); }
  diagnosis(id:string) { return this.http.get<{diagnosis:{code:string;scene_id:number}|null;recovery:RecoverySummary|null}>(`${this.base}/jobs/${id}/diagnosis`); }
  prepareSceneRetry(id:string, scene_id:number) { return this.http.post<{prepared:boolean;scene_id:number}>(`${this.base}/jobs/${id}/prepare-scene-retry`, {scene_id,output_absent:true}); }
  submit(kind:string, body:object) { return this.http.post<Job>(`${this.base}/jobs/${kind}`, body); }
  action(id:string, action:string) { return this.http.post<Job>(`${this.base}/jobs/${id}/${action}`, {}); }
  usage() { return this.http.get<{states:{state:string;calls:number;amount_usd:number}[]}>(`${this.base}/usage`); }
  analytics() { return this.http.get<{projects:{channel:string|null;project:string|null;amount_usd:number}[];days:{day:string;amount_usd:number}[];scene_days:{day:string;count:number}[]}>(`${this.base}/usage/analytics`); }
  providers() { return this.http.get<{mode:string;providers:{name:string;model:string|null;reasoning_effort:string|null}[]}>(`${this.base}/providers`); }
  events(id:string): Observable<JobEvent> {
    let cursor = 0;
    return new Observable<JobEvent>(subscriber => {
      let stopped = false; let socket: ReturnType<typeof webSocket<JobEvent>> | undefined; let reconnect: ReturnType<typeof setTimeout>;
      const connect = () => {
        socket = webSocket<JobEvent>(`${this.base.replace(/^http/, 'ws')}/jobs/${id}/events?after_id=${cursor}`);
        socket.subscribe({next:event => { if (event.id) cursor = Math.max(cursor,event.id); subscriber.next(event); }, error:() => { if(!stopped) reconnect=setTimeout(connect,3000); }, complete:() => { if(!stopped) reconnect=setTimeout(connect,3000); }});
      };
      connect(); return () => { stopped=true; clearTimeout(reconnect); socket?.complete(); };
    });
  }
}
