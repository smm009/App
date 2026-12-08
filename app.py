import os
import json
import time
import asyncio
import subprocess
import tempfile
from flask import Flask, request, jsonify, send_file, after_this_request
from google import genai
from google.genai import types
import edge_tts
from gtts import gTTS

app = Flask(__name__)


async def _run_edge_tts(text: str, voice_type: str, output_audio_path: str) -> None:
    voice = "km-KH-SreymomNeural" if voice_type == "female" else "km-KH-PisethNeural"
    communicate = edge_tts.Communicate(text, voice, rate="+18%", pitch="+0Hz")
    await communicate.save(output_audio_path)


def generate_segment_tts(text: str, voice_type: str, output_audio_path: str) -> str:
    try:
        asyncio.run(_run_edge_tts(text, voice_type, output_audio_path))
        if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 0:
            return "edge_tts"
    except Exception:
        pass

    tts = gTTS(text=text, lang="km")
    tts.save(output_audio_path)
    return "gtts"


def get_media_duration(file_path: str) -> float:
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            file_path,
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT).decode().strip()
        return max(0.5, float(out))
    except Exception:
        return 3.0


def parse_segments_from_text(raw_text: str, range_duration: float) -> list:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        data = json.loads(cleaned)
        if isinstance(data, list) and len(data) > 0:
            return data
    except Exception:
        pass

    sentences = [s.strip() for s in cleaned.replace("។", ".").split(".") if s.strip()]
    if not sentences:
        sentences = [cleaned] if cleaned else ["សូមទស្សនាបន្ត។"]

    step = range_duration / len(sentences)
    fallback = []
    for i, sent in enumerate(sentences):
        start_t = round(i * step, 2)
        end_t = round(min(range_duration, (i + 1) * step), 2)
        fallback.append({"start": start_t, "end": end_t, "text": sent})
    return fallback


def build_synced_voiceover(
    segments: list,
    voice_type: str,
    range_duration: float,
    temp_dir: str,
    ts: int,
) -> str:
    synced_wav = os.path.join(temp_dir, f"synced_khmer_{ts}.wav")
    inputs = []
    filter_parts = []
    mix_labels = []

    valid_idx = 0
    for idx, seg in enumerate(segments):
        text = (seg.get("text") or "").strip()
        if not text:
            continue

        start_sec = float(seg.get("start", 0.0))
        end_sec = float(seg.get("end", start_sec + 3.0))
        if start_sec < 0:
            start_sec = 0.0
        if start_sec >= range_duration:
            continue

        slot_duration = max(0.8, min(end_sec, range_duration) - start_sec)
        raw_mp3 = os.path.join(temp_dir, f"seg_{ts}_{idx}.mp3")
        engine = generate_segment_tts(text, voice_type, raw_mp3)

        seg_dur = get_media_duration(raw_mp3)
        base_tempo = 1.20 if engine == "gtts" else 1.0
        adjusted_dur = seg_dur / base_tempo

        atempo_filters = []
        if base_tempo != 1.0:
            atempo_filters.append(f"atempo={base_tempo:.2f}")

        if adjusted_dur > slot_duration:
            ratio = adjusted_dur / slot_duration
            extra_tempo = min(1.5, ratio)
            atempo_filters.append(f"atempo={extra_tempo:.2f}")

        delay_ms = int(start_sec * 1000)
        chain = ",".join(atempo_filters) + "," if atempo_filters else ""
        label = f"s{valid_idx}"
        inputs.extend(["-i", raw_mp3])
        filter_parts.append(
            f"[{valid_idx}:a]{chain}highpass=f=80,volume=2.2,adelay={delay_ms}|{delay_ms}[{label}]"
        )
        mix_labels.append(f"[{label}]")
        valid_idx += 1

    if not mix_labels:
        raise RuntimeError("មិនអាចបង្កើតសំឡេងតាមឈុតវីដេអូបានទេ")

    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0:dropout_transition=0,"
        f"apad=whole_dur={range_duration:.2f},loudnorm[final_a]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[final_a]",
        "-t",
        f"{range_duration:.2f}",
        synced_wav,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return synced_wav


def cleanup_files(*paths: str) -> None:
    for path in paths:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


@app.route("/", methods=["GET"])
@app.route("/health", methods=["GET"])
def health_check():
    return jsonify({"status": "ok", "message": "Khmer Video Dubbing Server is running"}), 200


@app.route("/process-video", methods=["POST"])
def process_video():
    input_video_path = None
    trimmed_video_path = None
    synced_audio_path = None
    output_video_path = None
    uploaded_video = None
    client = None

    try:
        if "video" not in request.files:
            return jsonify({"error": "មិនមានឯកសារវីដេអូផ្ញើមកទេ (No video file provided)"}), 400

        api_key = request.form.get("api_key", "").strip()
        if not api_key:
            return jsonify({"error": "សូមបញ្ចូល Gemini API Key ជាមុនសិន!"}), 400

        video_file = request.files["video"]
        voice_type = request.form.get("voice_type", "female").strip().lower()
        if voice_type not in ("female", "male"):
            voice_type = "female"

        remove_text = request.form.get("remove_text", "false").strip().lower() == "true"

        temp_dir = tempfile.gettempdir()
        timestamp = int(time.time() * 1000)
        input_video_path = os.path.join(temp_dir, f"input_{timestamp}.mp4")
        trimmed_video_path = os.path.join(temp_dir, f"trimmed_{timestamp}.mp4")
        output_video_path = os.path.join(temp_dir, f"output_{timestamp}.mp4")

        video_file.save(input_video_path)
        total_duration = get_media_duration(input_video_path)

        raw_start = request.form.get("start_sec", "0").strip()
        raw_end = request.form.get("end_sec", "").strip()

        try:
            start_sec = max(0.0, float(raw_start)) if raw_start else 0.0
        except ValueError:
            start_sec = 0.0

        # កែតម្រូវពេលវេលាស្វ័យប្រវត្តិ (Auto-clamp) ដើម្បីកុំឱ្យជាប់ Error 400
        if start_sec >= total_duration:
            start_sec = 0.0

        try:
            end_sec = float(raw_end) if raw_end else total_duration
        except ValueError:
            end_sec = total_duration

        if end_sec <= start_sec:
            end_sec = total_duration

        end_sec = min(total_duration, max(min(total_duration, start_sec + 1.0), end_sec))
        range_duration = max(0.5, end_sec - start_sec)

        trim_cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_sec:.2f}",
            "-t",
            f"{range_duration:.2f}",
            "-i",
            input_video_path,
            "-c:v",
            "copy",
            "-an",
            "-sn",
            trimmed_video_path,
        ]
        subprocess.run(trim_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        client = genai.Client(api_key=api_key)
        uploaded_video = client.files.upload(file=trimmed_video_path)

        while uploaded_video.state.name == "PROCESSING":
            time.sleep(2)
            uploaded_video = client.files.get(name=uploaded_video.name)

        if uploaded_video.state.name == "FAILED":
            cleanup_files(input_video_path, trimmed_video_path, output_video_path)
            return jsonify({"error": "Gemini មិនអាចដំណើរការឯកសារវីដេអូនេះបានទេ"}), 500

        prompt = (
            f"ផ្នែកវីដេអូនេះមានរយៈពេល {range_duration:.1f} វិនាទី។ "
            "អ្នកជាអ្នកនិយាយរៀបរាប់សាច់រឿងវីដេអូជាភាសាខ្មែរ ដោយនិយាយតាមសកម្មភាព និងការនិយាយរបស់តួអង្គក្នុងវីដេអូម្ដងមួយឈុតៗ។ "
            "សូមបំបែកជាឈុតៗតាមពេលវេលា (start និង end គិតពី 0 ដល់រយៈពេលផ្នែកនេះ ជាវិនាទី) ហើយសរសេរអត្ថបទភាសាខ្មែរខ្លីៗ ងាយនិយាយតាមវីដេអូ "
            "ឱ្យស៊ីនឹងសកម្មភាពក្នុងវីដេអូ។ "
            "ប្រើភាសានិយាយរៀបរាប់រឿងធម្មតា (ដូចជា៖ កំលោះនេះ ស្រាប់តែ ភ្លាមនោះ)។ "
            "ផ្ដល់តែ JSON array នៃ object ដែលមាន key: start (number), end (number), text (string) ប៉ុណ្ណោះ។"
        )

        # Retry ស្វ័យប្រវត្តិ និងប្តូរ Model បម្រុងប្រសិនបើ Gemini ជាប់ 503 / 429
        models_to_try = ["gemini-3.5-flash-lite", "gemini-2.5-flash"]
        response = None
        last_err = None

        for model_name in models_to_try:
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=[uploaded_video, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                        ),
                    )
                    break
                except Exception as err:
                    last_err = err
                    err_str = str(err)
                    if "503" in err_str or "UNAVAILABLE" in err_str or "429" in err_str:
                        time.sleep(3 * (attempt + 1))
                        continue
                    raise
            if response is not None:
                break

        if response is None:
            raise RuntimeError(f"Server របស់ Gemini កំពុងមមាញឹកខ្លាំង សូមព្យាយាមម្តងទៀតបន្តិចក្រោយ៖ {last_err}")

        try:
            client.files.delete(name=uploaded_video.name)
            uploaded_video = None
        except Exception:
            pass

        segments = parse_segments_from_text(response.text or "", range_duration)
        synced_audio_path = build_synced_voiceover(
            segments, voice_type, range_duration, temp_dir, timestamp
        )

        if remove_text:
            vf_filter = (
                "delogo=x=iw*0.04:y=ih*0.76:w=iw*0.92:h=ih*0.20:show=0,"
                "delogo=x=iw*0.04:y=ih*0.03:w=iw*0.92:h=ih*0.12:show=0"
            )
            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-i",
                trimmed_video_path,
                "-i",
                synced_audio_path,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-vf",
                vf_filter,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-sn",
                "-shortest",
                output_video_path,
            ]
        else:
            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-i",
                trimmed_video_path,
                "-i",
                synced_audio_path,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-sn",
                "-shortest",
                output_video_path,
            ]

        subprocess.run(ffmpeg_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        @after_this_request
        def remove_temp_files(resp):
            temp_seg_files = [
                os.path.join(temp_dir, f)
                for f in os.listdir(temp_dir)
                if f.startswith(f"seg_{timestamp}_")
            ]
            cleanup_files(
                input_video_path,
                trimmed_video_path,
                synced_audio_path,
                output_video_path,
                *temp_seg_files,
            )
            return resp

        return send_file(
            output_video_path,
            as_attachment=True,
            download_name="khmer_dubbed_video.mp4",
            mimetype="video/mp4",
        )

    except subprocess.CalledProcessError as e:
        cleanup_files(input_video_path, trimmed_video_path, synced_audio_path, output_video_path)
        err_msg = e.stderr.decode("utf-8", errors="ignore") if e.stderr else str(e)
        return jsonify({"error": f"FFmpeg error: {err_msg}"}), 500
    except Exception as e:
        if client and uploaded_video:
            try:
                client.files.delete(name=uploaded_video.name)
            except Exception:
                pass
        cleanup_files(input_video_path, trimmed_video_path, synced_audio_path, output_video_path)
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port, debug=False)
