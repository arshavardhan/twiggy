import { useCallback, useEffect, useRef, useState } from "react";

/* Voice ordering with the browser's Web Speech API (no server, no extra API key).
   - Speech in: SpeechRecognition (Chrome, Edge, Safari). en-IN understands Indian English and Hinglish spoken in
     Roman script, which is what Genie's parser expects.
   - Speech out: speechSynthesis, preferring an Indian English voice (or Hindi for Hinglish replies).
   Voice input is sent as an ordinary chat message, so it passes the same deterministic approval gate as typing:
   an order is only placed after an explicit "yes, place the order" / "haan, order kar do". */

type Rec = {
  lang: string; interimResults: boolean; continuous: boolean; maxAlternatives: number;
  onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void; stop: () => void; abort: () => void;
};

function getRecognitionCtor(): (new () => Rec) | null {
  const w = globalThis as unknown as { SpeechRecognition?: new () => Rec; webkitSpeechRecognition?: new () => Rec };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/** Plain, speakable text: no markdown, no long numbered lists or preview blocks. */
export function speakable(text: string): string {
  let t = text.replace(/\*\*Order preview[\s\S]*?\*\*Total ([^*]+)\*\*[^\n]*/i, "The total is $1.");
  t = t.replace(/^\s*\d+\.\s.*$/gm, "").replace(/https?:\/\/\S+/g, "the link shown on screen");
  t = t.replace(/[*`_#>]/g, "").replace(/•/g, "").replace(/·/g, ",").replace(/₹\s?/g, "rupees ");
  return t.replace(/\n{2,}/g, ". ").replace(/\s+/g, " ").trim();
}

export function useVoice(onFinal: (text: string) => void) {
  const Ctor = getRecognitionCtor();
  const canListen = !!Ctor;
  const canSpeak = typeof globalThis !== "undefined" && "speechSynthesis" in globalThis;
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState("");
  const [speakReplies, setSpeakReplies] = useState(() => {
    try { return localStorage.getItem("twiggy.speak") === "1"; } catch { return false; }
  });
  const [handsFree, setHandsFree] = useState(false);
  const recRef = useRef<Rec | null>(null);
  const finalRef = useRef(onFinal);
  finalRef.current = onFinal;
  const handsFreeRef = useRef(handsFree);
  handsFreeRef.current = handsFree;

  useEffect(() => {
    try { localStorage.setItem("twiggy.speak", speakReplies ? "1" : "0"); } catch { /* ignore */ }
  }, [speakReplies]);

  const start = useCallback(() => {
    if (!Ctor) { setError("Voice input isn't supported in this browser. Try Chrome, Edge or Safari."); return; }
    try { globalThis.speechSynthesis?.cancel(); } catch { /* ignore */ }
    const rec = new Ctor();
    rec.lang = "en-IN";
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;
    let finalText = "";
    rec.onresult = (e) => {
      let live = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) finalText += r[0].transcript; else live += r[0].transcript;
      }
      setInterim((finalText + " " + live).trim());
    };
    rec.onerror = (e) => {
      setError(e.error === "not-allowed" || e.error === "service-not-allowed"
        ? "Microphone access was blocked. Allow it in the browser's site settings."
        : e.error === "no-speech" ? "I didn't hear anything. Tap the mic and try again." : `Voice error: ${e.error}`);
    };
    rec.onend = () => {
      setListening(false);
      setInterim("");
      const text = finalText.trim();
      if (text) finalRef.current(text);
    };
    recRef.current = rec;
    setError("");
    setListening(true);
    rec.start();
  }, [Ctor]);

  const stop = useCallback(() => { recRef.current?.stop(); }, []);

  const speak = useCallback((text: string, lang: "en" | "hinglish" = "en") => {
    if (!canSpeak || !speakReplies) return;
    const say = speakable(text);
    if (!say) return;
    const synth = globalThis.speechSynthesis;
    synth.cancel();
    const u = new SpeechSynthesisUtterance(say);
    const voices = synth.getVoices();
    const want = lang === "hinglish" ? ["hi-IN", "en-IN"] : ["en-IN", "en-GB", "en-US"];
    u.voice = want.map((l) => voices.find((v) => v.lang === l)).find(Boolean) ?? null;
    u.lang = u.voice?.lang ?? (lang === "hinglish" ? "hi-IN" : "en-IN");
    u.rate = 1.02;
    u.onend = () => { if (handsFreeRef.current) start(); };   // conversation mode: listen again after speaking
    synth.speak(u);
  }, [canSpeak, speakReplies, start]);

  useEffect(() => () => { recRef.current?.abort(); try { globalThis.speechSynthesis?.cancel(); } catch { /* */ } }, []);

  return { canListen, canSpeak, listening, interim, error, setError, start, stop, speak,
           speakReplies, setSpeakReplies, handsFree, setHandsFree };
}
