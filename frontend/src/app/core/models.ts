export interface Channel { id: string; name: string; description?: string; input_type?: string; strategy?: string; postproduction?: Record<string, unknown> }
export interface Project { channel: string; project: string; name: string; status: string | null; thumbnail: string | null; updated: number }
export interface Scene { id: number; status: string | null; duration_seconds?: number; narration_es?: string; t2v_prompt_en?: string; prompt?: string; image_prompt?: string; reference_image?: string }
export interface Details { channel: string; project: string; name: string; status: string; story: string; scenes: Scene[] }
export interface Artifact { path: string; size: number }
export interface Job { id: string; channel: string; project: string; kind: string; state: string; created_at: string; updated_at: string; error: string | null; source: string | null; branding: boolean | number }
export interface JobEvent { id?: number; type: string; data: Record<string, unknown>; created_at?: string }
export interface Services { comfyui: {available: boolean}; ollama: {available: boolean} }
