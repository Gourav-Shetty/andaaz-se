"""Generate a Hinglish Gajar ka Halwa cooking narration MP3 for dev testing.

Supports:
  - Amazon Polly (requires AWS credentials in us-east-1; neural hi-IN voice Kajal)
  - edge-tts (optional local fallback: pip install edge-tts)
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

NARRATION_LINES = [
    "तो आज हम बना रहे हैं घर वाला गाजर का हलवा, बिल्कुल दादी के अंदाज़ से।",
    "सबसे पहले एक भारी कढ़ाई लो और medium low flame पर थोड़ा सा घी गरम करो, लगभग दो बड़े चम्मच।",
    "अब इसमें एक किलो कद्दूकस की हुई लाल गाजर डालो और अच्छे से चलाते रहो।",
    "गाजर को तब तक भूनो जब तक उसमें हल्की सी चमक न आ जाए और कच्ची खुशबू खत्म न हो जाए।",
    "इसमें करीब आठ से दस मिनट लगते हैं, बीच बीच में चलाना मत भूलना।",
    "देखो, गाजर का रंग थोड़ा गहरा हो गया है और किनारे पर थोड़ा पानी सूख गया है।",
    "अब डालो आधा लीटर full cream milk और हल्की आंच पर धीरे धीरे पकने दो।",
    "जब दूध लगभग आधा रह जाए और कढ़ाई के किनारों पर मलाई जैसी परत दिखने लगे, तब डालो चीनी अंदाज़ से।",
    "मैं आमतौर पर मुट्ठी भर चीनी से शुरू करती हूं, फिर चख कर थोड़ा और डाल देती हूं।",
    "आखिर में चुटकी भर इलायची पाउडर और ऊपर से भुने हुए बादाम काजू डालो, खुशबू कमाल आती है।",
    "बस, घी किनारे छोड़ दे तो हलवा तैयार है। गरम गरम परोसो।",
]


def generate_with_polly(output_path: Path, region: str, voice_id: str) -> None:
    import boto3

    polly = boto3.client("polly", region_name=region)
    ssml = "<speak>" + "<break time='500ms'/>".join(NARRATION_LINES) + "</speak>"
    engine = "neural" if voice_id == "Kajal" else "standard"
    resp = polly.synthesize_speech(
        Text=ssml,
        TextType="ssml",
        OutputFormat="mp3",
        VoiceId=voice_id,
        LanguageCode="hi-IN",
        Engine=engine,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(resp["AudioStream"].read())


async def _run_edge_tts(text: str, output_path: Path, voice: str) -> None:
    import edge_tts

    communicate = edge_tts.Communicate(text=text, voice=voice, rate="-6%")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    await communicate.save(str(output_path))


def generate_with_edge(output_path: Path, voice: str) -> None:
    text = " ... ".join(NARRATION_LINES)
    asyncio.run(_run_edge_tts(text, output_path, voice))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Hinglish cooking narration sample MP3.")
    parser.add_argument("--provider", choices=["polly", "edge"], default="polly")
    parser.add_argument("--output", default="samples/gajar_halwa.mp3")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--voice", default="")
    args = parser.parse_args()

    out = Path(args.output)
    if args.provider == "polly":
        voice = args.voice or "Kajal"
        print(f"Generating {out} with Amazon Polly ({voice}, hi-IN, {args.region})...")
        generate_with_polly(out, args.region, voice)
    else:
        voice = args.voice or "hi-IN-SwaraNeural"
        print(f"Generating {out} with edge-tts ({voice})...")
        generate_with_edge(out, voice)

    print(f"Done: {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
