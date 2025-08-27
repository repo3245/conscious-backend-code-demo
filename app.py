import os
import re
import json
import time
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

import firebase_admin
from firebase_admin import credentials, storage
from mutagen.mp3 import MP3  

from generate_text import generate_text
from generate_speech import generate_voice
from mix_audio import merge_audio_files, merge_cue_files
from run_audio import play_mp3 
from utils import generate_text_file
from config import (
    ADD_PROMPT_FS,
    ADD_PROMPT_M,
    ADD_PROMPT_O,
    ADD_PROMPT_R,
    ADD_PROMPT_WN,
)


load_dotenv()

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8080"))

GENERATE_AUDIO_TEXT_PATH = os.getenv("GENERATE_AUDIO_TEXT_PATH", "./audio_output")
CUES_DIR = os.getenv("CUES_DIR", "./cues")
SOUNDS_DIR = os.getenv("SOUNDS_DIR", "./sounds")

FIREBASE_CREDENTIALS = os.getenv("FIREBASE_CREDENTIALS")
FIREBASE_BUCKET = os.getenv("FIREBASE_BUCKET")

if not FIREBASE_CREDENTIALS or not FIREBASE_BUCKET:
    raise RuntimeError(
        "FIREBASE_CREDENTIALS and FIREBASE_BUCKET must be set in .env"
    )

cred = credentials.Certificate(FIREBASE_CREDENTIALS)
firebase_admin.initialize_app(cred, {"storageBucket": FIREBASE_BUCKET})

bucket = storage.bucket(FIREBASE_BUCKET)

app = FastAPI(title="Conscious Hypnosis Backend", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ALLOW_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def remove_dots_not_followed_by_spaces(file_path: str) -> None:
    """Replace periods not followed by a space with a space.
    Keeps TTS from running sentences together if upstream text lacks spacing.
    """
    with open(file_path, "r", encoding="utf-8") as f:
        text = f.read()
    text_without_dots = re.sub(r"\.(?!\s)", " ", text)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(text_without_dots)


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)

def generate_text_files(
    meditationTheme: Optional[str] = None,
    initialTechniques: Optional[str] = None,
    additionalTechniques: Optional[str] = None,
    desiredTone: Optional[str] = None,
    endingAffirmations: Optional[str] = None,
    specificDetails: Optional[str] = None,
    meditationFlow: Optional[str] = None,
    type_of_hypnosis: Optional[str] = None,
    sound_added: Optional[str] = None,
    prompt_template: Optional[str] = None,
    prompt_template2: Optional[str] = None,
    prompt_template3: Optional[str] = None,
):
    """Generate a script, write it to a text file, and return (filename, message)."""
    try:
        if type_of_hypnosis == "Brief Session Hypnosis":
            message = generate_text(type_of_hypnosis, sound_added, prompt_template)
        elif (
            meditationTheme
            or initialTechniques
            or additionalTechniques
            or desiredTone
            or endingAffirmations
            or specificDetails
            or meditationFlow
        ) is not None:
            message = generate_text(
                meditationTheme,
                initialTechniques,
                additionalTechniques,
                desiredTone,
                endingAffirmations,
                specificDetails,
                meditationFlow,
                type_of_hypnosis=None,
                sound_added=None,
                prompt_template=None,
            )
        else:
            message = generate_text(
                type_of_hypnosis,
                sound_added,
                prompt_template,
                prompt_template2,
                prompt_template3,
            )

        start = time.time()
        _ensure_dir(GENERATE_AUDIO_TEXT_PATH)
        filename = generate_text_file(message)
        end = time.time()
        print(f"Time to generate the text file: {round((end - start), 2)}s")

    except Exception as e:
        print("generate_text_files error:", e)
        raise

    return filename, message

def add_sound(
    sound_added: Optional[str],
    message: str,
    sound_selected_name: Optional[str],
    prompt_template: Optional[str],
):
    """Optionally append soundscape prompts and split around cue markers."""
    sound_cue_to_be_add = False
    before_sound_cue_text = None
    after_sound_cue_text = None

    if sound_added and sound_added.lower() == "yes":
  
        if sound_selected_name == "forest_sounds":
            message += ADD_PROMPT_FS
        elif sound_selected_name == "white_noise":
            message += ADD_PROMPT_WN
        elif sound_selected_name == "metronome":
            message += ADD_PROMPT_M
        elif sound_selected_name == "ocean":
            message += ADD_PROMPT_O
        elif sound_selected_name == "rain":
            message += ADD_PROMPT_R

 
        if "***Activate Cue***" in message:
            text_split_list = message.split("***Activate Cue***")
            before_sound_cue_text = text_split_list[0].format(
                query=prompt_template, sound=sound_selected_name
            )
            after_sound_cue_text = text_split_list[1].format(
                query=prompt_template, sound=sound_selected_name
            )
            sound_cue_to_be_add = True

    return sound_cue_to_be_add, before_sound_cue_text, after_sound_cue_text

def generate_sound_files(
    filename: str,
    message: str,
    sound_cue_to_be_add: bool,
    before_sound_cue_text: Optional[str],
    after_sound_cue_text: Optional[str],
):
    """Generate voice file(s) from text. If cue splitting enabled, generate two halves."""
    start = time.time()

    base_name = filename.split(".")[1].split("/")[-1]  # robust to ./a/b/c.txt
    mp3_file_path = os.path.join(GENERATE_AUDIO_TEXT_PATH, f"{base_name}.mp3")

    if not sound_cue_to_be_add:
        generate_voice(message, mp3_file_path)
        before_path = after_path = None
    else:
        directory = os.path.dirname(mp3_file_path)
        _ensure_dir(directory)
        before_path = os.path.join(directory, f"before_{base_name}.mp3")
        after_path = os.path.join(directory, f"after_{base_name}.mp3")
        generate_voice(before_sound_cue_text, before_path)
        generate_voice(after_sound_cue_text, after_path)

    end = time.time()
    print(f"Time to generate the sound file(s): {round((end - start), 2)}s")
    return mp3_file_path, before_path, after_path


def merge_audio_files_func(
    cues_selected: Optional[str],
    sound_selected: Optional[str],
    mp3_file_path: str,
    sound_cue_to_be_add: bool,
    before_path: Optional[str],
    after_path: Optional[str],
    sound_in_sec: Optional[int],
):
    """Merge cue/soundscape with TTS output according to user options."""
  
    if cues_selected is not None:
        merged_file_path = os.path.join(GENERATE_AUDIO_TEXT_PATH, "merged_final_file_1.mp3")
        cue_path = os.path.join(CUES_DIR, cues_selected)
        merge_audio_files(mp3_file_path, cue_path, merged_file_path)
        return merged_file_path

    if sound_selected is None:
        return mp3_file_path

    if sound_selected is not None and sound_cue_to_be_add:
        merged_file_final_path = os.path.join(GENERATE_AUDIO_TEXT_PATH, "merged_final_file_2.mp3")
        wav_sound_filename = os.path.join(SOUNDS_DIR, sound_selected)
        start = time.time()
        merge_cue_files(
            before_path,
            after_path,
            wav_sound_filename,
            merged_file_final_path,
            desired_duration_seconds=int(sound_in_sec or 0),
        )
        end = time.time()
        print(f"Time to mix the sound: {round((end - start), 2)}s")
        return merged_file_final_path

    return mp3_file_path

class HypnosisRequest(BaseModel):
    type_of_hypnosis: str
    sound_added: str
    sound_in_sec: int
    prompt_template: str
    prompt_template2: Optional[str] = None
    prompt_template3: Optional[str] = None
    sound_selected_name: str
    cues_selected: Optional[str] = None


class MeditationRequest(BaseModel):
    meditationTheme: str
    initialTechniques: Optional[str] = None
    additionalTechniques: Optional[str] = None
    desiredTone: Optional[str] = None
    endingAffirmations: Optional[str] = None
    specificDetails: Optional[str] = None
    meditationFlow: Optional[str] = None

@app.get("/")
def root():
    return {"message": "Backend is running 🚀"}


@app.post("/generate")
async def generate(request: HypnosisRequest):
    print("/generate started")
    print(request)

    filename, message = generate_text_files(
        type_of_hypnosis=request.type_of_hypnosis,
        sound_added=request.sound_added,
        prompt_template=request.prompt_template,
        prompt_template2=request.prompt_template2,
        prompt_template3=request.prompt_template3,
    )

    sound_cue_to_be_add, before_sound_cue_text, after_sound_cue_text = add_sound(
        request.sound_added, message, request.sound_selected_name, request.prompt_template
    )


    mp3_file_path, before_path, after_path = generate_sound_files(
        filename, message, sound_cue_to_be_add, before_sound_cue_text, after_sound_cue_text
    )

    merged_file_final_path = merge_audio_files_func(
        request.cues_selected,
        request.sound_selected_name.replace(" ", "_") + ".mp3" if request.sound_selected_name else None,
        mp3_file_path,
        sound_cue_to_be_add,
        before_path,
        after_path,
        request.sound_in_sec,
    )

    print("/generate finished")

    blob = bucket.blob("audio_files/" + os.path.basename(merged_file_final_path))
    blob.upload_from_filename(merged_file_final_path)
    file_url = blob.public_url

    result = {"merged_file_final_path": file_url}
    return Response(content=json.dumps({"result": result}), status_code=200)


@app.post("/generateMeditation")
async def generate_meditation(request: MeditationRequest):
    print("/generateMeditation started")
    print(request)

    filename, message = generate_text_files(
        meditationTheme=request.meditationTheme,
        initialTechniques=request.initialTechniques,
        additionalTechniques=request.additionalTechniques,
        desiredTone=request.desiredTone,
        endingAffirmations=request.endingAffirmations,
        specificDetails=request.specificDetails,
        meditationFlow=request.meditationFlow,
    )

    print("/generateMeditation finished")

    blob = bucket.blob("audio_files/" + os.path.basename(filename))
    blob.upload_from_filename(filename)
    file_url = blob.public_url

    result = {"merged_file_final_path": file_url}
    return Response(content=json.dumps({"result": result}), status_code=200)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, ws="none")
