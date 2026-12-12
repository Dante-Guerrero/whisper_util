"""Datos compartidos entre la interfaz, los motores y los exportadores."""

from dataclasses import dataclass, field


@dataclass
class Word:
    start: float
    end: float
    text: str
    speaker: str | None = None


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    speaker: str | None = None


@dataclass
class Transcript:
    text: str
    language: str | None
    segments: list[Segment]
    warnings: list[str] = field(default_factory=list)
    device: str | None = None


@dataclass(frozen=True)
class Options:
    engine: str = "openai"
    model: str = "base"
    language: str | None = None
    device: str = "auto"
    task: str = "transcribe"
    word_timestamps: bool = False
    initial_prompt: str | None = None
    vad: bool = False
    offline: bool = False
    diarize: bool = False
    min_speakers: int | None = None
    max_speakers: int | None = None
    speaker_names: dict[int, str] = field(default_factory=dict)
    formats: tuple[str, ...] = ("txt",)
    timestamps: bool = False
    split_channels: bool = False
    block_minutes: int | None = None
    group_turns: bool = False
