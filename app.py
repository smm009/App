import os
import time
import asyncio
import subprocess
import tempfile
from flask import Flask, request, jsonify, send_file
from google import genai
import edge_tts

app = Flask(__name__)

# មុខងារបង្កើតសំឡេងភាសាខ្មែរ (Text-to-Speech)
async def generate_khmer_tts(text, voice_type, output_audio_path):
    # ជ្រើសរើសសំឡេងខ្មែរ៖ ស្រី (Sreymom) ឬ ប្រុស (Piseth)
    voice = "km-KH-SreymomNeural" if voice_type == "female" else "km-KH-PisethNeural"
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(output_audio_path)

@app.route('/process-video', methods=['POST'])
def process_video():
    try:
        # ១. ពិនិត្យឯកសារវីដេអូ និង Gemini API Key
        if 'video' not in request.files:
            return jsonify({'error': 'មិនមានឯកសារវីដេអូផ្ញើមកទេ (No video file provided)'}), 400

        api_key = request.form.get('api_key', '').strip()
        if not api_key:
            return jsonify({'error': 'សូមបញ្ចូល Gemini API Key ជាមុនសិន!'}), 400

        video_file = request.files['video']
        voice_type = request.form.get('voice_type', 'female')

        # ២. រក្សាទុកវីដេអូបណ្តោះអាសន្ន
        temp_dir = tempfile.gettempdir()
        timestamp = int(time.time())
        input_video_path = os.path.join(temp_dir, f"input_{timestamp}.mp4")
        khmer_audio_path = os.path.join(temp_dir, f"audio_{timestamp}.mp3")
        output_video_path = os.path.join(temp_dir, f"output_{timestamp}.mp4")

        video_file.save(input_video_path)
        print(f"ទទួលបានវីដេអូ៖ {input_video_path}")

        # ៣. ភ្ជាប់ទៅ Gemini API ដើម្បីស្ដាប់ និងបកប្រែសាច់រឿងក្នុងវីដេអូជាភាសាខ្មែរ
        client = genai.Client(api_key=api_key)
        print("កំពុងបញ្ជូនវីដេអូទៅ Gemini AI...")
        uploaded_video = client.files.upload(file=input_video_path)

        # រង់ចាំរហូតដល់ Gemini ដំណើរការឯកសារវីដេអូរួចរាល់
        while uploaded_video.state.name == "PROCESSING":
            time.sleep(2)
            uploaded_video = client.files.get(name=uploaded_video.name)

        if uploaded_video.state.name == "FAILED":
            return jsonify({'error': 'Gemini មិនអាចអានវីដេអូនេះបានទេ'}), 500

        prompt = (
            "សូមស្ដាប់ការនិយាយ ឬមើលសកម្មភាពក្នុងវីដេអូនេះ រួចបកប្រែ និងសរសេរជាអត្ថបទនិយាយ (Voiceover script) "
            "ជាភាសាខ្មែរដែលមានន័យធម្មជាតិ ងាយស្ដាប់ និងស៊ីចង្វាក់នឹងរយៈពេលវីដេអូ។ "
            "សូមផ្ដល់តែអត្ថបទសម្រាប់អានប៉ុណ្ណោះ មិនបាច់ដាក់ចំណងជើង ឬសញ្ញាផ្សេងៗឡើយ។"
        )

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[uploaded_video, prompt]
        )

        # លុបវីដេអូចេញពី Gemini Cloud វិញដើម្បីសុវត្ថិភាព
        client.files.delete(name=uploaded_video.name)

        khmer_script = response.text.strip()
        print(f"អត្ថបទខ្មែរដែលបង្កើតបាន៖ {khmer_script}")

        # ៤. បំប្លែងអត្ថបទខ្មែរទៅជាសំឡេងនិយាយ (MP3)
        asyncio.run(generate_khmer_tts(khmer_script, voice_type, khmer_audio_path))

        # ៥. ប្រើ FFmpeg ដើម្បីជំនួសសំឡេងដើមក្នុងវីដេអូ ដោយសំឡេងភាសាខ្មែរថ្មី
        ffmpeg_cmd = [
            "ffmpeg", "-y",
            "-i", input_video_path,
            "-i", khmer_audio_path,
            "-c:v", "copy",
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-shortest",
            output_video_path
        ]
        subprocess.run(ffmpeg_cmd, check=True)

        # ៦. ផ្ញើវីដេអូដែលប្តូរសំឡេងរួចត្រឡប់ទៅ Flutter
        return send_file(
            output_video_path,
            as_attachment=True,
            download_name='khmer_dubbed_video.mp4',
            mimetype='video/mp4'
        )

    except Exception as e:
        print(f"កើតបញ្ហា Error: {str(e)}")
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
