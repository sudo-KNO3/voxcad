//! voxcad-voice: push-to-talk speech input for terminal apps such as Claude Code.
//!
//! It runs the app inside its own pseudo-terminal and passes your keyboard
//! through untouched. Press Ctrl+Space (or F8) to start talking and again to
//! stop: the speech is transcribed locally with Whisper and typed into the
//! app's prompt, ready for you to check and press Enter.
//!
//! Running the app inside a pty is what makes this work on Wayland, where
//! programs are not allowed to type into other windows.

use std::io::{Read, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

use anyhow::{bail, Context, Result};
use portable_pty::{native_pty_system, CommandBuilder, MasterPty, PtySize};
use whisper_rs::{FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters};

const SAMPLE_RATE: usize = 16_000;
const IDLE_TITLE: &str = "voxcad-voice · Ctrl+Space to talk";
const HELP: &str = "\
voxcad-voice: talk to a terminal app (default: claude) with push-to-talk.

USAGE:
    voxcad-voice [OPTIONS] [-- COMMAND [ARGS...]]

OPTIONS:
    --model PATH   Whisper ggml model (default: ~/.local/share/voxcad/whisper/ggml-base.en.bin)
    --send         Press Enter automatically after the text is typed
    --lang CODE    Spoken language, e.g. en, fr, auto (default: en)
    --transcribe FILE
                   Transcribe a 16 kHz mono 16-bit WAV/raw file, print the text and exit
    -h, --help     Show this help

KEYS (inside the app):
    Ctrl+Space or F8   start / stop talking

The window title shows when it is listening and transcribing.";

/// Byte sequences terminals send for the push-to-talk keys.
const HOTKEYS: &[&[u8]] = &[
    b"\x00",        // Ctrl+Space (also Ctrl+@)
    b"\x1b[19~",    // F8
    b"\x1b[32;5u",  // Ctrl+Space under the kitty keyboard protocol
];

struct Options {
    model: PathBuf,
    send: bool,
    lang: String,
    transcribe_file: Option<PathBuf>,
    command: Vec<String>,
}

fn parse_args() -> Result<Options> {
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    let mut opts = Options {
        model: PathBuf::from(home).join(".local/share/voxcad/whisper/ggml-base.en.bin"),
        send: false,
        lang: "en".into(),
        transcribe_file: None,
        command: vec!["claude".into()],
    };
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "-h" | "--help" => {
                println!("{HELP}");
                std::process::exit(0);
            }
            "--model" => opts.model = args.next().context("--model needs a path")?.into(),
            "--send" => opts.send = true,
            "--lang" => opts.lang = args.next().context("--lang needs a code")?,
            "--transcribe" => {
                opts.transcribe_file = Some(args.next().context("--transcribe needs a file")?.into())
            }
            "--" => {
                let rest: Vec<String> = args.by_ref().collect();
                if rest.is_empty() {
                    bail!("nothing after `--`");
                }
                opts.command = rest;
            }
            other => bail!("unknown option {other:?} (see --help)"),
        }
    }
    Ok(opts)
}

// ---------------------------------------------------------------- recording

/// A running microphone capture: raw 16 kHz mono s16le from pw-record/arecord.
struct Recording {
    child: Child,
    reader: JoinHandle<Vec<u8>>,
}

impl Recording {
    fn start() -> Result<Self> {
        let candidates: [(&str, &[&str]); 2] = [
            ("pw-record", &["--rate", "16000", "--channels", "1", "--format", "s16", "-"]),
            ("arecord", &["-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw", "-"]),
        ];
        for (prog, args) in candidates {
            let spawned = Command::new(prog)
                .args(args)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .spawn();
            if let Ok(mut child) = spawned {
                let mut out = child.stdout.take().expect("piped stdout");
                let reader = thread::spawn(move || {
                    let mut buf = Vec::new();
                    let _ = out.read_to_end(&mut buf);
                    buf
                });
                return Ok(Self { child, reader });
            }
        }
        bail!("no recorder found: install PipeWire (pw-record) or alsa-utils (arecord)")
    }

    /// Stop recording and return the audio as f32 samples in [-1, 1].
    fn stop(mut self) -> Vec<f32> {
        let _ = self.child.kill();
        let _ = self.child.wait();
        pcm16_to_f32(&self.reader.join().unwrap_or_default())
    }
}

fn pcm16_to_f32(bytes: &[u8]) -> Vec<f32> {
    bytes
        .chunks_exact(2)
        .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0)
        .collect()
}

/// The PCM payload of a WAV file (its `data` chunk), or the input unchanged if raw.
fn strip_wav_header(bytes: &[u8]) -> &[u8] {
    if bytes.len() < 12 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return bytes;
    }
    let mut i = 12;
    while i + 8 <= bytes.len() {
        let size = u32::from_le_bytes([bytes[i + 4], bytes[i + 5], bytes[i + 6], bytes[i + 7]]) as usize;
        if &bytes[i..i + 4] == b"data" {
            return &bytes[i + 8..(i + 8 + size).min(bytes.len())];
        }
        i += 8 + size + (size & 1);
    }
    bytes
}

// ------------------------------------------------------------ transcription

fn transcribe(ctx: &WhisperContext, lang: &str, mut audio: Vec<f32>) -> Result<String> {
    if audio.len() < SAMPLE_RATE / 4 {
        return Ok(String::new()); // under a quarter second: nothing said
    }
    if audio.len() < SAMPLE_RATE + SAMPLE_RATE / 10 {
        audio.resize(SAMPLE_RATE + SAMPLE_RATE / 10, 0.0); // whisper wants >= ~1 s
    }
    let mut state = ctx.create_state()?;
    let mut params = FullParams::new(SamplingStrategy::Greedy { best_of: 1 });
    params.set_language(Some(lang));
    let threads = thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(6);
    params.set_n_threads(threads as i32);
    params.set_no_context(true);
    // Whisper encodes a fixed 30 s window (1500 frames, 50 per second) unless told
    // otherwise. Sizing it to the clip, plus headroom, makes short commands several
    // times faster with no practical loss in accuracy.
    let frames = (audio.len() * 50 / SAMPLE_RATE + 128).min(1500);
    params.set_audio_ctx(frames as i32);
    params.set_no_timestamps(true);
    params.set_suppress_blank(true);
    params.set_print_progress(false);
    params.set_print_realtime(false);
    params.set_print_special(false);
    params.set_print_timestamps(false);
    state.full(params, &audio)?;

    let mut text = String::new();
    for i in 0..state.full_n_segments() {
        if let Some(seg) = state.get_segment(i) {
            text.push_str(&seg.to_str_lossy()?);
        }
    }
    Ok(clean(&text))
}

/// Drop Whisper's non-speech markers ("[BLANK_AUDIO]", "(wind blowing)") and tidy spaces.
fn clean(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let (mut depth, mut starred) = (0i32, false);
    for c in raw.chars() {
        match c {
            '[' | '(' => depth += 1,
            ']' | ')' => depth = (depth - 1).max(0),
            '*' => starred = !starred,
            _ if depth == 0 && !starred => out.push(c),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

// --------------------------------------------------------------- terminal

fn set_title(title: &str) {
    // OSC 0 sets the window title; it does not touch the app's screen.
    let mut out = std::io::stdout().lock();
    let _ = write!(out, "\x1b]0;{title}\x07");
    let _ = out.flush();
}

fn term_size() -> PtySize {
    let (cols, rows) = crossterm::terminal::size().unwrap_or((80, 24));
    PtySize { rows, cols, pixel_width: 0, pixel_height: 0 }
}

/// Find the first push-to-talk key in `buf`: (start, length).
fn find_hotkey(buf: &[u8]) -> Option<(usize, usize)> {
    HOTKEYS
        .iter()
        .filter_map(|k| buf.windows(k.len()).position(|w| w == *k).map(|p| (p, k.len())))
        .min()
}

enum Voice {
    Idle,
    Listening(Recording),
}

fn run(opts: Options) -> Result<i32> {
    if !opts.model.exists() {
        bail!(
            "Whisper model not found at {}\nDownload it with:\n  mkdir -p ~/.local/share/voxcad/whisper && curl -L -o {} \\\n    https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin",
            opts.model.display(),
            opts.model.display()
        );
    }
    whisper_rs::install_logging_hooks(); // keep whisper.cpp quiet: its logs would corrupt the app's screen
    eprintln!("voxcad-voice: loading speech model…");
    let ctx = Arc::new(
        WhisperContext::new_with_params(&opts.model, WhisperContextParameters::default())
            .context("could not load the Whisper model")?,
    );

    if let Some(path) = &opts.transcribe_file {
        let bytes = std::fs::read(path).with_context(|| format!("reading {}", path.display()))?;
        let started = std::time::Instant::now();
        let text = transcribe(&ctx, &opts.lang, pcm16_to_f32(strip_wav_header(&bytes)))?;
        eprintln!("voxcad-voice: transcribed in {:.2}s", started.elapsed().as_secs_f32());
        println!("{text}");
        return Ok(0);
    }

    let pair = native_pty_system().openpty(term_size())?;
    let mut cmd = CommandBuilder::new(&opts.command[0]);
    cmd.args(&opts.command[1..]);
    cmd.cwd(std::env::current_dir()?);
    let mut child = pair
        .slave
        .spawn_command(cmd)
        .with_context(|| format!("could not start {:?}", opts.command[0]))?;
    drop(pair.slave);

    let master: Arc<Mutex<Box<dyn MasterPty + Send>>> = Arc::new(Mutex::new(pair.master));
    let mut pty_out = master.lock().unwrap().try_clone_reader()?;
    let pty_in: Arc<Mutex<Box<dyn Write + Send>>> =
        Arc::new(Mutex::new(master.lock().unwrap().take_writer()?));

    crossterm::terminal::enable_raw_mode()?;
    set_title(IDLE_TITLE);

    // app output -> our terminal
    thread::spawn(move || {
        let mut buf = [0u8; 8192];
        let mut out = std::io::stdout();
        while let Ok(n) = pty_out.read(&mut buf) {
            if n == 0 || out.write_all(&buf[..n]).is_err() {
                break;
            }
            let _ = out.flush();
        }
    });

    // window resizes -> the app
    {
        let master = Arc::clone(&master);
        let mut signals = signal_hook::iterator::Signals::new([signal_hook::consts::SIGWINCH])?;
        thread::spawn(move || {
            for _ in signals.forever() {
                let _ = master.lock().unwrap().resize(term_size());
            }
        });
    }

    // our keyboard -> the app, intercepting the push-to-talk key
    {
        let pty_in = Arc::clone(&pty_in);
        let ctx = Arc::clone(&ctx);
        let (send, lang) = (opts.send, opts.lang.clone());
        thread::spawn(move || {
            let mut voice = Voice::Idle;
            let busy = Arc::new(Mutex::new(false)); // a transcription is in progress
            let mut stdin = std::io::stdin().lock();
            let mut buf = [0u8; 4096];
            while let Ok(n) = stdin.read(&mut buf) {
                if n == 0 {
                    break;
                }
                let mut chunk = &buf[..n];
                while let Some((at, len)) = find_hotkey(chunk) {
                    let _ = pty_in.lock().unwrap().write_all(&chunk[..at]);
                    chunk = &chunk[at + len..];
                    voice = match std::mem::replace(&mut voice, Voice::Idle) {
                        Voice::Idle if *busy.lock().unwrap() => Voice::Idle, // still transcribing
                        Voice::Idle => match Recording::start() {
                            Ok(rec) => {
                                set_title("🎙 Listening… (Ctrl+Space to stop)");
                                Voice::Listening(rec)
                            }
                            Err(e) => {
                                set_title(&format!("voxcad-voice: {e}"));
                                Voice::Idle
                            }
                        },
                        Voice::Listening(rec) => {
                            set_title("⏳ Transcribing…");
                            let audio = rec.stop();
                            let (ctx, pty_in, busy, lang) =
                                (Arc::clone(&ctx), Arc::clone(&pty_in), Arc::clone(&busy), lang.clone());
                            *busy.lock().unwrap() = true;
                            thread::spawn(move || {
                                match transcribe(&ctx, &lang, audio) {
                                    Ok(text) if !text.is_empty() => {
                                        let mut w = pty_in.lock().unwrap();
                                        let _ = w.write_all(text.as_bytes());
                                        if send {
                                            let _ = w.write_all(b"\r");
                                        }
                                        let _ = w.flush();
                                        set_title(IDLE_TITLE);
                                    }
                                    Ok(_) => set_title("voxcad-voice: didn't catch that · Ctrl+Space to retry"),
                                    Err(e) => set_title(&format!("voxcad-voice: transcription failed: {e}")),
                                }
                                *busy.lock().unwrap() = false;
                            });
                            Voice::Idle
                        }
                    };
                }
                let mut w = pty_in.lock().unwrap();
                let _ = w.write_all(chunk);
                let _ = w.flush();
            }
        });
    }

    let status = child.wait()?;
    crossterm::terminal::disable_raw_mode()?;
    Ok(status.exit_code() as i32)
}

fn main() {
    let code = match parse_args().and_then(run) {
        Ok(code) => code,
        Err(e) => {
            let _ = crossterm::terminal::disable_raw_mode();
            eprintln!("voxcad-voice: {e:#}");
            1
        }
    };
    std::process::exit(code);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_ctrl_space_and_f8() {
        assert_eq!(find_hotkey(b"ab\x00cd"), Some((2, 1)));
        assert_eq!(find_hotkey(b"x\x1b[19~"), Some((1, 5)));
        assert_eq!(find_hotkey(b"\x1b[32;5u"), Some((0, 7)));
        assert_eq!(find_hotkey(b"plain text"), None);
    }

    #[test]
    fn cleans_whisper_markers() {
        assert_eq!(clean(" [BLANK_AUDIO]"), "");
        assert_eq!(clean(" Make it (coughs) wider."), "Make it wider.");
        assert_eq!(clean("  hello   world "), "hello world");
        assert_eq!(clean("*music* make a bracket"), "make a bracket");
    }
}
