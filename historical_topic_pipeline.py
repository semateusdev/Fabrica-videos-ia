"""Autonomous, recoverable Colombia topic-to-T2V production."""
import hashlib
import json
import os
import re
import tempfile
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import requests
from generar_proyecto import save_json
from generar_videos import submit_workflow,wait_for_completion,get_video_result,COMFYUI_URL
from recuperar_generacion import check_generation
from gpu_coordinator import gpu_lock,before_comfy
from historical_assembly import probe_video,assemble
from media_tools import resolve_media_tool
from historical_t2v_workflow import build_t2v,frame_count_for_duration
def save_report(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_json(Path(path), value)

PIPELINE='historical_t2v_v1'


def _sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _decode_video(path, timeout=180):
    ffmpeg=resolve_media_tool('ffmpeg')
    result=subprocess.run([ffmpeg,'-nostdin','-v','error','-i',str(path),'-map','0','-f','null','-'],
                          capture_output=True,text=True,timeout=timeout)
    if result.returncode:
        raise ValueError('FFmpeg could not decode video: '+(result.stderr or result.stdout)[-1000:])
    return {'ffmpeg_decode':'passed'}


def verify_executed_graph(history, state):
    """Verify the actual history, not merely the locally prepared graph."""
    record=history.get('prompt')
    graph=record[2] if isinstance(record,list) and len(record)>2 else None
    if not isinstance(graph,dict): raise ValueError('ComfyUI history has no executed graph')
    nodes=[n for n in graph.values() if n.get('class_type')=='MiniMaxH3ImageToVideo']
    if len(nodes)!=1 or 'image' in nodes[0].get('inputs',{}): raise ValueError('Executed graph is not direct T2V')
    if any(n.get('class_type')=='LoadImage' or 'lora' in n.get('class_type','').casefold() for n in graph.values()):
        raise ValueError('Executed graph contains an image or LoRA node')
    expected=state['workflow']
    if set(graph)!=set(expected): raise ValueError('Executed graph has different nodes than submitted')
    for node_id, node in expected.items():
        if (graph.get(node_id,{}).get('class_type')!=node.get('class_type') or
                graph.get(node_id,{}).get('inputs')!=node.get('inputs')):
            raise ValueError('Executed graph differs from submitted node '+node_id)
    return hashlib.sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest()


def _download_video(video, target):
    target=Path(target); target.parent.mkdir(parents=True,exist_ok=True)
    params={k:video.get(k,'output' if k=='type' else '') for k in ('filename','subfolder','type')}
    if not params['filename']: raise ValueError('Missing ComfyUI output filename')
    with requests.get(COMFYUI_URL+'/view',params=params,stream=True,timeout=120) as response:
        response.raise_for_status()
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
            name=tmp.name
            try:
                for chunk in response.iter_content(chunk_size=1024*1024):
                    if chunk: tmp.write(chunk)
                tmp.flush(); os.fsync(tmp.fileno())
            except Exception:
                tmp.close(); os.unlink(name); raise
    try:
        if not Path(name).stat().st_size: raise ValueError('Empty video output')
        try: os.link(name,target)
        except FileExistsError:
            if _sha(name)!=_sha(target): raise RuntimeError('Existing clip differs from recovered output')
    finally: os.unlink(name)
    return target


def generate_topic_project(project_dir):
    project=Path(project_dir).resolve(); meta_path=project/'proyecto.json'
    metadata=json.loads(meta_path.read_text(encoding='utf-8'))
    if metadata.get('channel')!='colombia_antano' or metadata.get('pipeline')!=PIPELINE: raise ValueError('Not a topic-to-T2V Colombia project')
    scenes=json.loads((project/'escenas.json').read_text(encoding='utf-8'))['scenes']
    if len(scenes)!=metadata['scene_count'] or any(s.get('duration_seconds')!=metadata['duration_per_scene'] or not s.get('t2v_prompt_en') for s in scenes):
        raise ValueError('Invalid creative scene count, duration or prompt')
    states={s['id']:s for s in metadata['scenes']}
    if set(states)!={s['id'] for s in scenes}: raise ValueError('Plan and state differ')
    for scene in scenes:
        state=states[scene['id']]; default_clip=f'videos/escena_{scene["id"]:03d}.mp4'
        if state.get('status')=='completed':
            if state.get('prompt')!=scene['t2v_prompt_en']:
                history=list(state.get('generation_history',[])); history.append({k:v for k,v in state.items() if k!='generation_history'})
                revision=int(state.get('revision',1))+1
                state.clear(); state.update({'id':scene['id'],'status':'pending','revision':revision,
                    'clip':f'videos/escena_{scene["id"]:03d}_r{revision:02d}.mp4','generation_history':history})
                save_json(meta_path,metadata)
        clip=(project/state.get('clip',default_clip)).resolve()
        if state.get('status')=='completed':
            if not clip.is_file() or _sha(clip)!=state.get('clip_sha256'): raise ValueError('Completed clip missing or changed')
            probe=probe_video(clip); expected=state.get('generated_duration_seconds')
            if not isinstance(expected,(int,float)) or abs(probe['duration']-expected)>0.25: raise ValueError('Recovered clip duration differs from the submitted MiniMax frame count')
            _decode_video(clip)
            continue
        if clip.exists() and not state.get('prompt_id'):
            raise RuntimeError('Untracked scene clip exists; recover its provenance before submitting another generation')
        if state.get('prompt_id') and state.get('prompt')!=scene['t2v_prompt_en']:
            raise RuntimeError('An in-flight scene prompt differs from the current plan; inspect the ComfyUI job before retrying')
        try:
            if state.get('submission_uncertain') and not state.get('prompt_id'): raise RuntimeError('Previous submission outcome unknown; inspect ComfyUI before retrying')
            prompt_id=state.get('prompt_id'); result=None
            with gpu_lock():
                before_comfy(prompt_id=prompt_id)
                if prompt_id:
                    status,previous=check_generation(prompt_id)
                    if status=='completed': result=previous
                    elif status=='generating': result=wait_for_completion(prompt_id)
                    else: raise RuntimeError(f'Existing ComfyUI job is {status}; inspect before retrying')
                if result is None:
                    graph=build_t2v(scene,project.name)
                    graph_hash=hashlib.sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest()
                    state.update({'status':'generating','submission_uncertain':True,'workflow':graph,'workflow_sha256':graph_hash,
                                  'seed':graph['140:129']['inputs']['noise_seed'],'prompt':scene['t2v_prompt_en'],
                                  'requested_duration_seconds':scene['duration_seconds'],
                                  'generated_duration_seconds':frame_count_for_duration(scene['duration_seconds'])/24,
                                  'source_ids':scene['source_ids'],'submitted_at':datetime.now(timezone.utc).isoformat()})
                    metadata['status']='generating'; save_json(meta_path,metadata)
                    prompt_id=submit_workflow(graph); state['prompt_id']=prompt_id; state.pop('submission_uncertain',None); save_json(meta_path,metadata)
                    result=wait_for_completion(prompt_id)
            state['history_graph_sha256']=verify_executed_graph(result,state)
            video=get_video_result(result); _download_video(video,clip); probe=probe_video(clip); decode=_decode_video(clip)
            if abs(probe['duration']-state['generated_duration_seconds'])>0.25: raise ValueError('MiniMax output duration does not match the submitted frame count')
            state.update({'status':'completed','video':video,'clip':clip.relative_to(project).as_posix(),'clip_sha256':_sha(clip),'probe':probe,'decode':decode})
            state.pop('error',None); save_json(meta_path,metadata)
        except Exception as exc:
            state['status']='technical_error';state['error']=str(exc);metadata['status']='technical_error';save_json(meta_path,metadata);raise
    metadata['status']='clips_completed';save_json(meta_path,metadata)
    return metadata


def deliver_topic_project(project_dir, audio_settings=None):
    project=Path(project_dir).resolve(); meta_path=project/'proyecto.json'; metadata=json.loads(meta_path.read_text(encoding='utf-8'))
    if metadata.get('pipeline')!=PIPELINE: raise ValueError('Not a topic-to-T2V project')
    scenes=json.loads((project/'escenas.json').read_text(encoding='utf-8'))['scenes']; states={s['id']:s for s in metadata['scenes']}
    clips=[]
    for scene in scenes:
        state=states[scene['id']]; path=(project/state['clip']).resolve()
        if state.get('status')!='completed' or not path.is_relative_to(project/'videos') or _sha(path)!=state.get('clip_sha256'): raise ValueError('Clip is missing, changed or incomplete')
        clips.append(path)
    fingerprints=[_sha(p) for p in clips]
    for revision in range(1,101):
        suffix='' if revision==1 else f'_r{revision:02d}'
        final=project/'final'/f'video_final_reconstruccion{suffix}.mp4'
        checkpoint=project/'final'/f'video_final_reconstruccion{suffix}.assembly.json'
        if final.is_file() and checkpoint.is_file():
            candidate=json.loads(checkpoint.read_text(encoding='utf-8'))
            if (candidate.get('presentation_policy')=='disclosure_mute_v1' and candidate.get('clip_sha256')==fingerprints and candidate.get('final_sha256')==_sha(final)
                and candidate.get('probe')==probe_video(final)):
                record=candidate; break
            continue
        if final.exists() or checkpoint.exists(): continue
        probe=assemble(clips,final,audio='mute',disclosure='RECONSTRUCCION GENERADA CON IA'); decode=_decode_video(final)
        record={'schema_version':1,'clip_sha256':fingerprints,'final_sha256':_sha(final),'probe':probe,'decode':decode,
                'visual_disclosure':'RECONSTRUCCION GENERADA CON IA','presentation_policy':'disclosure_mute_v1','revision':revision}
        save_report(checkpoint,record); break
    else: raise FileExistsError('No unambiguous non-overwriting final assembly name was available')
    _decode_video(final)
    # The disclosed silent assembly remains immutable and is the video source for audio delivery.
    from audio_production import default_settings, produce_audio
    silent_final = final
    silent_record = record
    final, audio_record = produce_audio(project, silent_final, clips, scenes, **(default_settings() if audio_settings is None else audio_settings))
    record = {'schema_version': 2, 'revision': silent_record['revision'],
              'presentation_policy': 'disclosure_narration_v1',
              'visual_disclosure': silent_record['visual_disclosure'],
              'silent_assembly': silent_final.relative_to(project).as_posix(),
              'silent_assembly_sha256': silent_record['final_sha256'], **audio_record}
    delivery=project/'delivery'; delivery.mkdir(exist_ok=True)
    context=json.loads((project/'creative/research.json').read_text(encoding='utf-8'))
    script=['# Guion — reconstrucción con inteligencia artificial','']
    for scene in scenes: script += [f'## Escena {scene["id"]}',scene['narration_es'],'']
    delivery_suffix='' if record['revision']==1 else f"_r{record['revision']:02d}"
    script_path=delivery/f'guion{delivery_suffix}.md'
    script_text='\n'.join(script)
    if script_path.exists() and script_path.read_text(encoding='utf-8')!=script_text:
        raise FileExistsError('Existing delivery script differs; preserve it before assembling')
    if not script_path.exists(): script_path.write_text(script_text,encoding='utf-8')
    manifest={'schema_version':1,'topic':metadata['topic'],'disclosure':'AI-generated historical reconstruction; not archival footage.',
              'visual_disclosure':'RECONSTRUCCION GENERADA CON IA',
              'research':'creative/research.json', 'sources':context['sources'], 'limitations':context['limitations'],
              'scenes':[{'id':scene['id'],'narration_es':scene['narration_es'],'prompt':scene['t2v_prompt_en'],
                         'source_ids':scene.get('source_ids',[]),
                         'workflow_checkpoint':'proyecto.json',
                         'requested_duration_seconds':states[scene['id']]['requested_duration_seconds'],
                         'generated_duration_seconds':states[scene['id']]['generated_duration_seconds'],
                         'revision':states[scene['id']].get('revision',1),
                         'previous_generations':states[scene['id']].get('generation_history',[]),
                         'clip':states[scene['id']]['clip'],'clip_sha256':states[scene['id']]['clip_sha256'],
                         'prompt_id':states[scene['id']]['prompt_id'],'workflow_sha256':states[scene['id']]['workflow_sha256']} for scene in scenes],
              'final':{'path':final.relative_to(project).as_posix(),**record},'published':False}
    manifest_path=delivery/f'manifest{delivery_suffix}.json'
    for revision in range(2,101):
        if not manifest_path.exists() or json.loads(manifest_path.read_text(encoding='utf-8'))==manifest: break
        manifest_path=delivery/f'manifest_r{revision:02d}.json'
    else: raise FileExistsError('No available non-overwriting delivery manifest name')
    if not manifest_path.exists(): save_report(manifest_path,manifest)
    metadata['delivery_manifest']=manifest_path.relative_to(project).as_posix()
    metadata['status']='completed';metadata['final_video']=final.relative_to(project).as_posix();save_json(meta_path,metadata)
    return manifest


def recover_topic_state(project_dir):
    """Restore completed clip state from the preserved delivery manifest and ComfyUI history."""
    project=Path(project_dir).resolve(); meta_path=project/'proyecto.json'
    metadata=json.loads(meta_path.read_text(encoding='utf-8'))
    if metadata.get('pipeline')!=PIPELINE: raise ValueError('Not a topic-to-T2V Colombia project')
    manifest_path=project/metadata.get('delivery_manifest','delivery/manifest.json')
    if not manifest_path.is_file(): raise FileNotFoundError('No preserved delivery manifest to recover from')
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    scenes=json.loads((project/'escenas.json').read_text(encoding='utf-8'))['scenes']
    plan={scene['id']:scene for scene in scenes}; old={scene['id']:scene for scene in manifest.get('scenes',[])}
    if set(plan)!=set(old) or not plan: raise ValueError('Plan and preserved manifest have different scenes')
    queue=requests.get(COMFYUI_URL+'/queue',timeout=10);queue.raise_for_status();queue=queue.json()
    if queue.get('queue_running') or queue.get('queue_pending'): raise RuntimeError('Cannot recover while ComfyUI jobs are active')
    all_history=requests.get(COMFYUI_URL+'/history',params={'max_items':1000},timeout=30)
    all_history.raise_for_status()
    all_history=all_history.json()
    restored=[]; report=[]
    for scene_id,scene in plan.items():
        prior=old[scene_id]; prompt_id=prior.get('prompt_id')
        if not isinstance(prompt_id,str) or not prompt_id: raise ValueError(f'Scene {scene_id} lacks its original ComfyUI prompt ID')
        clip=(project/prior['clip']).resolve()
        if not clip.is_relative_to(project/'videos') or not clip.is_file() or _sha(clip)!=prior.get('clip_sha256'):
            raise ValueError(f'Scene {scene_id} clip does not match its preserved hash')
        response=requests.get(COMFYUI_URL+'/history/'+prompt_id,timeout=15);response.raise_for_status()
        history=response.json().get(prompt_id)
        if not isinstance(history,dict) or history.get('status',{}).get('status_str')!='success' or not history.get('status',{}).get('completed'):
            raise ValueError(f'Scene {scene_id} original ComfyUI job is not a completed success')
        graph=history.get('prompt',[None,None,None])[2]
        if not isinstance(graph,dict): raise ValueError(f'Scene {scene_id} ComfyUI history lacks its executed graph')
        graph_hash=hashlib.sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest()
        video_nodes=[node for node in graph.values() if node.get('class_type')=='MiniMaxH3ImageToVideo']
        if len(video_nodes)!=1 or video_nodes[0].get('inputs',{}).get('prompt')!=scene['t2v_prompt_en']:
            raise ValueError(f'Scene {scene_id} executed graph differs from its preserved text prompt')
        inputs=video_nodes[0]['inputs']
        if 'image' in inputs or any('lora' in node.get('class_type','').lower() or node.get('class_type')=='LoadImage' for node in graph.values()):
            raise ValueError(f'Scene {scene_id} executed graph is not direct base-model T2V')
        outputs=history.get('outputs',{}).get('92',{})
        files=outputs.get('images') or outputs.get('videos') or []
        if not files: raise ValueError(f'Scene {scene_id} ComfyUI history lacks its video output record')
        probe=probe_video(clip)
        expected=prior.get('generated_duration_seconds')
        if not isinstance(expected,(int,float)) or abs(probe['duration']-expected)>0.25:
            raise ValueError(f'Scene {scene_id} clip duration differs from its recorded generation')
        decode=_decode_video(clip)
        start=next((entry[1] for entry in history['status'].get('messages',[]) if entry[0]=='execution_start'),{})
        revision_match=re.search(r'_r(\d+)$',Path(prior['clip']).stem)
        revision=int(revision_match.group(1)) if revision_match else 1
        previous=list(prior.get('previous_generations',[]))
        if revision>1:
            # Reconstruct lineage from retained sibling clips and their actual ComfyUI history.
            known={entry.get('revision'):entry for entry in previous if isinstance(entry,dict)}
            previous=[]
            for prior_revision in range(1,revision):
                old_clip_name=f'escena_{scene_id:03d}.mp4' if prior_revision==1 else f'escena_{scene_id:03d}_r{prior_revision:02d}.mp4'
                old_clip=(project/'videos'/old_clip_name)
                if not old_clip.is_file():
                    continue
                old_record=known.get(prior_revision)
                match_job=None
                match_graph=None
                if not old_record or not old_record.get('prompt_id'):
                    for candidate_id,candidate in all_history.items():
                        candidate_graph=(candidate.get('prompt',[None,None,None])[2] or {})
                        candidate_nodes=[n for n in candidate_graph.values() if isinstance(n,dict) and n.get('class_type')=='MiniMaxH3ImageToVideo']
                        outputs=candidate.get('outputs',{}).get('92',{}).get('images',[])
                        expected_name=f'Colombia_{project.name}_escena_{scene_id:03d}_{prior_revision:05d}_'
                        if (candidate.get('status',{}).get('status_str')=='success' and len(candidate_nodes)==1
                            and any(str(item.get('filename','')).startswith(expected_name) for item in outputs if isinstance(item,dict))):
                            match_job=candidate
                            match_graph=candidate_graph
                            match_id=candidate_id
                            break
                old_probe=probe_video(old_clip)
                if not old_record:
                    old_record={'revision':prior_revision,'status':'completed','clip':old_clip.relative_to(project).as_posix(),
                        'clip_sha256':_sha(old_clip),'probe':old_probe,'decode':_decode_video(old_clip)}
                if match_job and match_graph:
                    old_node=next(n for n in match_graph.values() if isinstance(n,dict) and n.get('class_type')=='MiniMaxH3ImageToVideo')
                    old_record.update({'prompt_id':match_id,'prompt':old_node['inputs'].get('prompt'),
                        'workflow_sha256':hashlib.sha256(json.dumps(match_graph,sort_keys=True).encode()).hexdigest(),
                        'workflow':match_graph,'source_ids':prior.get('source_ids',[])})
                previous.append(old_record)
        state={'id':scene_id,'status':'completed','prompt_id':prompt_id,'workflow':graph,
            'workflow_sha256':prior.get('workflow_sha256'),'history_graph_sha256':graph_hash,
            'seed':graph.get('140:129',{}).get('inputs',{}).get('noise_seed'),
            'prompt':inputs['prompt'],'requested_duration_seconds':prior['requested_duration_seconds'],
            'generated_duration_seconds':expected,'source_ids':prior['source_ids'],
            'submitted_at':datetime.fromtimestamp(start.get('timestamp',0)/1000,timezone.utc).isoformat() if start.get('timestamp') else None,
            'clip':prior['clip'],'clip_sha256':prior['clip_sha256'],'video':files[0],'probe':probe,'decode':decode,
            'revision':revision,'generation_history':previous}
        restored.append(state)
        report.append({'scene_id':scene_id,'prompt_id':prompt_id,'clip_sha256':state['clip_sha256'],
            'history_graph_sha256':graph_hash,'status':'completed','probe':probe,'decode':decode,
            'input_image_linked':False,'lora_nodes':0})
    metadata['scenes']=restored;metadata['status']='clips_completed';metadata.pop('error',None)
    save_json(meta_path,metadata)
    save_report(project/'research'/'recovery_report.json',{'method':'ComfyUI history plus delivery manifest hash verification',
        'scenes':report,'recovered_at':datetime.now(timezone.utc).isoformat()})
    return {'status':metadata['status'],'scenes':report}


def produce(topic, *, name=None, count=3, duration=10, plan_only=False, research=True):
    if not isinstance(topic,str) or not topic.strip() or count<1 or duration<1: raise ValueError('Topic and positive scene parameters required')
    from project_manager import create_project
    if name:
        project=create_project('colombia_antano',name,topic)
    else:
        project=None
        for suffix in range(1,101):
            candidate=topic if suffix==1 else f'{topic} ({suffix})'
            try:
                project=create_project('colombia_antano',candidate,topic); break
            except FileExistsError:
                continue
        if project is None: raise FileExistsError('Could not reserve a unique topic project name')
    print(f'Historical T2V project: {project}')
    meta_path=project/'proyecto.json'; metadata=json.loads(meta_path.read_text(encoding='utf-8'))
    metadata.update({'pipeline':PIPELINE,'topic':topic,'scene_count':count,'duration_per_scene':duration});save_json(meta_path,metadata)
    from colombia_creative import prepare
    prepare(project,topic,count,duration,research=research)
    if plan_only:
        return project
    return resume_topic(project)


def resume_topic(project_dir):
    project=Path(project_dir).resolve(); meta=json.loads((project/'proyecto.json').read_text(encoding='utf-8'))
    if meta.get('channel')!='colombia_antano': raise ValueError('Not a Colombia project')
    if meta.get('pipeline')!=PIPELINE:
        if any(s.get('prompt_id') and s.get('status') not in ('completed','rejected') or s.get('submission_uncertain') for s in meta.get('scenes',[])):
            raise RuntimeError('Legacy project has an unresolved generation; inspect its ComfyUI job before migration')
        topic=meta.get('topic') or (project/'historia.txt').read_text(encoding='utf-8').strip()
        old_scenes=json.loads((project/'escenas.json').read_text(encoding='utf-8')).get('scenes',[]) if (project/'escenas.json').exists() else []
        count=meta.get('scene_count') or len(old_scenes)
        duration=meta.get('duration_per_scene') or (old_scenes[0].get('duration_seconds') if old_scenes else None)
        if not topic or not count or not duration: raise ValueError('Legacy project lacks topic, scene count or duration for migration')
        migrated=project.parent/(project.name+'_creative_migration')
        if migrated.exists():
            migrated_meta=json.loads((migrated/'proyecto.json').read_text(encoding='utf-8'))
            if (migrated_meta.get('pipeline')!=PIPELINE or migrated_meta.get('topic')!=topic or
                migrated_meta.get('scene_count')!=count or migrated_meta.get('duration_per_scene')!=duration):
                raise ValueError('Existing migration project does not match the original request')
            return resume_topic(migrated)
        return produce(topic,name=migrated.name,count=count,duration=duration)
    if (project/'escenas.json').exists() and not (project/'creative/research.json').exists():
        scenes=json.loads((project/'escenas.json').read_text(encoding='utf-8')).get('scenes',[])
        if any(not s.get('t2v_prompt_en') for s in scenes):
            raise ValueError('Existing plan is not direct T2V; preserve it and migrate as a new creative project')
        save_report(project/'creative/research.json',{'sources':[],'limitations':['Existing T2V plan reused; original research artifacts remain in research/.']})
    if not (project/'escenas.json').exists():
        from colombia_creative import prepare
        prepare(project,meta['topic'],count=meta['scene_count'],duration=meta['duration_per_scene'])
    generate_topic_project(project)
    return deliver_topic_project(project)
