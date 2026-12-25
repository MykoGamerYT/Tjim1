from pathlib import Path
from datetime import datetime
import secrets, threading, uuid
import numpy as np
import soundfile as sf
import torch
from flask import Flask, jsonify, request, send_from_directory, abort
from flask_cors import CORS

ROOT=Path(__file__).resolve().parent
AUDIO_DIR=ROOT/"generated"
AUDIO_DIR.mkdir(exist_ok=True)
KEY_FILE=ROOT/"tjim1_access_key.txt"
MODEL_ID="facebook/musicgen-small"
ALLOWED_SECONDS=(15,30,45,60)
if not KEY_FILE.exists():
    KEY_FILE.write_text(secrets.token_urlsafe(32),encoding="utf-8")
ACCESS_KEY=KEY_FILE.read_text(encoding="utf-8").strip()
if len(ACCESS_KEY)<32:
    raise RuntimeError("Invalid access key. Keep tjim1_access_key.txt private.")

app=Flask(__name__)
app.config["MAX_CONTENT_LENGTH"]=16*1024
CORS(app,resources={
    r"/api/*":{"origins":["https://mykogameryt.github.io","http://127.0.0.1:8765","http://localhost:8765"],"allow_headers":["Content-Type","X-Tjim1-Key"]},
    r"/audio/*":{"origins":["https://mykogameryt.github.io","http://127.0.0.1:8765","http://localhost:8765"],"allow_headers":["X-Tjim1-Key"]}
})
model=None
processor=None
model_lock=threading.Lock()
generation_lock=threading.Lock()
loading=False
load_error=None

@app.before_request
def protect_private_routes():
    if request.method=="OPTIONS":
        return None
    if request.path.startswith("/api/") or request.path.startswith("/audio/"):
        supplied=request.headers.get("X-Tjim1-Key","")
        if not secrets.compare_digest(supplied,ACCESS_KEY):
            return jsonify({"error":"Access key missing or incorrect."}),401

@app.get("/")
def home():
    return send_from_directory(ROOT,"index.html")

@app.get("/api/status")
def status():
    return jsonify({"ok":True,"engine":"MusicGen Small","model_id":MODEL_ID,"device":"CPU","loaded":model is not None,"loading":loading,"busy":generation_lock.locked(),"error":load_error,"mode":"instrumental","max_seconds":60})

@app.get("/api/tracks")
def tracks():
    items=[]
    for p in sorted(AUDIO_DIR.glob("*.wav"),key=lambda x:x.stat().st_mtime,reverse=True):
        items.append({"name":p.name,"url":f"/audio/{p.name}","created":datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes"),"bytes":p.stat().st_size})
    return jsonify(items[:20])

@app.get("/audio/<path:filename>")
def audio(filename):
    if Path(filename).name!=filename or not filename.endswith(".wav"):
        abort(404)
    return send_from_directory(AUDIO_DIR,filename,as_attachment=False)

def load_model():
    global model,processor,loading,load_error
    if model is not None:return
    with model_lock:
        if model is not None:return
        loading=True
        load_error=None
        try:
            torch.set_num_threads(4)
            from transformers import AutoProcessor,MusicgenForConditionalGeneration
            processor=AutoProcessor.from_pretrained(MODEL_ID)
            model=MusicgenForConditionalGeneration.from_pretrained(MODEL_ID,torch_dtype=torch.float32,low_cpu_mem_usage=True)
            model.to("cpu")
            model.eval()
        except Exception as exc:
            load_error=f"{type(exc).__name__}: {exc}"
            raise
        finally:
            loading=False

def generate_segment(prompt,seconds):
    inputs=processor(text=[prompt+", instrumental music, no vocals, no singing, no speech"],padding=True,return_tensors="pt")
    with torch.inference_mode():
        output=model.generate(**inputs,do_sample=True,guidance_scale=3,max_new_tokens=seconds*50)
    # SoundFile layout: frames x channels
    return output[0].detach().cpu().numpy().T

@app.post("/api/generate")
def generate():
    data=request.get_json(silent=True) or {}
    prompt=str(data.get("prompt","")).strip()
    try: seconds=int(data.get("seconds",15))
    except (TypeError,ValueError): seconds=15
    if not prompt:return jsonify({"error":"Write a music prompt first."}),400
    if len(prompt)>500:return jsonify({"error":"Keep the prompt under 500 characters."}),400
    if seconds not in ALLOWED_SECONDS:return jsonify({"error":"Choose 15, 30, 45 or 60 seconds."}),400
    if not generation_lock.acquire(blocking=False):
        return jsonify({"error":"Tjim1 is busy making another track. Please wait."}),409
    try:
        load_model()
        sample_rate=int(processor.feature_extractor.sampling_rate)
        segments=[]
        remaining=seconds
        index=0
        while remaining>0:
            length=min(30,remaining)
            segment_prompt=prompt if index==0 else prompt+", same musical style and instrumentation, a natural continuation"
            app.logger.info("Generating segment %s (%s seconds)",index+1,length)
            segments.append(generate_segment(segment_prompt,length))
            remaining-=length
            index+=1
        waveform=np.concatenate(segments,axis=0) if len(segments)>1 else segments[0]
        if len(segments)>1:
            fade=max(1,int(sample_rate*0.18))
            midpoint=segments[0].shape[0]
            left=max(0,midpoint-fade)
            right=min(waveform.shape[0],midpoint+fade)
            count=right-left
            if count>1:
                ramp=np.linspace(1.0,0.0,count,dtype=np.float32)
                waveform[left:right,:]*=(0.65+0.35*np.abs(2*ramp-1))[:,None]
        filename=f"tjim1_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.wav"
        sf.write(AUDIO_DIR/filename,waveform,sample_rate,subtype="PCM_16")
        actual=waveform.shape[0]/sample_rate
        return jsonify({"ok":True,"name":filename,"url":f"/audio/{filename}","sample_rate":sample_rate,"seconds_requested":seconds,"seconds_actual":round(actual,2),"segments":len(segments)})
    except Exception as exc:
        app.logger.exception("Music generation failed")
        return jsonify({"error":f"{type(exc).__name__}: {exc}"}),500
    finally:
        generation_lock.release()

if __name__=="__main__":
    print("Tjim1 instrumental engine: http://127.0.0.1:8765/")
    print(f"Private access key file: {KEY_FILE}")
    print("Never upload tjim1_access_key.txt to GitHub.")
    app.run(host="127.0.0.1",port=8765,threaded=True)