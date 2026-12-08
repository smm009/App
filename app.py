import os
import time
import asyncio
import subprocess
import tempfile
from flask import Flask, request, jsonify, send_file, after_this_request
from google import genai
import edge_tts
from gtts import gTTS

app = Flask(__name__)


async def _run_edge_tts(text: str, voice_type: str, output_audio_path: str) -> None:
    voice = "km-KH-SreymomNeural" if voice_type == "female" else "km-KH-PisethNeural"
    communicate = edge_tts.Communicate(text, voice, rate="+15%", pitch="+0Hz")
    await communicate.save(output_audio_path)


def generate_khmer_tts(text: str, voice_type: str, output_audio_path: str) -> str:
    try:
        asyncio.run(_run_edge_tts(text, voice_type, output_audio_path))
        if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 0:
            return "edge_tts"
    except Exception:
        pass

    tts = gTTS(text=text, lang="km")
    tts.save(output_audio_path)
    return "gtts"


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
    khmer_audio_path = None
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

        temp_dir = tempfile.gettempdir()
        timestamp = int(time.time() * 1000)
        input_video_path = os.path.join(temp_dir, f"input_{timestamp}.mp4")
        khmer_audio_path = os.path.join(temp_dir, f"audio_{timestamp}.mp3")
        output_video_path = os.path.join(temp_dir, f"output_{timestamp}.mp4")

        video_file.save(input_video_path)

        client = genai.Client(api_key=api_key)
        uploaded_video = client.files.upload(file=input_video_path)

        while uploaded_video.state.name == "PROCESSING":
            time.sleep(2)
            uploaded_video = client.files.get(name=uploaded_video.name)

        if uploaded_video.state.name == "FAILED":
            cleanup_files(input_video_path, khmer_audio_path, output_video_path)
            return jsonify({"error": "Gemini មិនអាចដំណើរការឯកសារវីដេអូនេះបានទេ"}), 500

        prompt = (
            "អ្នកជាអ្នកនិយាយរៀបរាប់សាច់រឿងវីដេអូខ្លីជាភាសាខ្មែរ ដោយនិយាយតាមសកម្មភាព និងសាច់រឿងក្នុងវីដេអូ។ "
            "សូមសរសេរអត្ថបទឱ្យខ្លី ខ្លឹមសារ ច្បាស់ ស្វាហាប់ និងស៊ីពេលជាមួយឈុតនីមួយៗក្នុងវីដេអូ។ "
            "ប្រើភាសានិយាយរៀបរាប់រឿងធម្មតា (ឧទាហរណ៍៖ កំលោះនេះ ស្រាប់តែ ភ្លាមនោះ ប៉ុន្តែ)។ "
            "ផ្ដល់តែអត្ថបទសម្រាប់អានប៉ុណ្ណោះ ហាមដាក់ចំណងជើង សញ្ញាផ្កាយ Emoji ឬ Markdown ឡើយ។"
        )

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[uploaded_video, prompt],
        )

        try:
            client.files.delete(name=uploaded_video.name)
            uploaded_video = None
        except Exception:
            pass

        khmer_script = (response.text or "").strip()
        if not khmer_script:
            cleanup_files(input_video_path, khmer_audio_path, output_video_path)
            return jsonify({"error": "Gemini មិនបានបង្កើតអត្ថបទភាសាខ្មែរទេ"}), 500

        tts_engine = generate_khmer_tts(khmer_script, voice_type, khmer_audio_path)

        # រក្សាភ្លេង/សំឡេងដើម (បន្ថយមក 0.25) ហើយលាយជាមួយសំឡេងខ្មែរដែលដំឡើងឱ្យឮខ្លាំងនិងច្បាស់
        tempo_filter = "atempo=1.18," if tts_engine == "gtts" else ""
        filter_complex = (
            f"[0:a]volume=0.25[orig];"
            f"[1:a]{tempo_filter}highpass=f=80,volume=2.0,loudnorm[dub];"
            f"[orig][dub]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )

        ffmpeg_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            input_video_path,
            "-i",
            khmer_audio_path,
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            output_video_path,
        ]
        subprocess.run(ffmpeg_cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        @after_this_request
        def remove_temp_files(resp):
            cleanup_files(input_video_path, khmer_audio_path, output_video_path)
            return resp

        return send_file(
            output_video_path,
            as_attachment=True,
            download_name="khmer_dubbed_video.mp4",
            mimetype="video/mp4",
        )

    except subprocess.CalledProcessError as e:
        cleanup_files(input_video_path, khmer_audio_path, output_video_path)
        err_msg = e.stderr.decode("utf-8", errors="ignore") if e.stderr else str(e)
        return jsonify({"error": f"FFmpeg error: {err_msg}"}), 500
    except Exception as e:
        if client and uploaded_video:
            try:
                client.files.delete(name=uploaded_video.name)
            except Exception:
                pass
        cleanup_files(input_video_path, khmer_audio_path, output_video_path)
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port, debug=False)
