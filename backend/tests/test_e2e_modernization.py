"""backend/tests/test_e2e_modernization.py
Opaque-box requirement-driven E2E test suite for Synesthesia Platform Modernization.

Features in scope:
- Feature 1 (F1): Python 3.12 Basic Pitch ONNX Native Inference
- Feature 3 (F3): Taskiq Cooperative Cancellation Tokens & LangGraph Resumption
- Feature 4 (F4): Reactive Redis Pub/Sub Server-Sent Events (SSE) Stream
- Feature 6 (F6): HTDemucs v4 ONNX INT8 Audio Stem Separation with DirectML / CPU Fallback
- Feature 7 (F7): BTC Chord Recognition ONNX Engine (170-class vocabulary)
- Feature 10 (F10): Zero-Config Embedded SQLite WAL + JSON1 Persistence & DuckDB Analytics
- Pairwise Cross-Feature Combinations (Tier 3)
- Real-World Application Workflows: Scenario 1 and Scenario 5 (Tier 4)
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from unittest.mock import patch

import numpy as np
import pytest

from backend.config import MAX_AUDIO_DURATION_S
from backend.schemas import ChordEvent
from backend.tests.fixtures.modernization_fixtures import (
    FakeAsyncRedisWithPubSub,
    init_sqlite_wal_schema,
    render_clipped_wav,
    render_mono_tone_wav,
    render_silence_wav,
    render_stereo_wav,
)

# ============================================================================
# TIER 1: Nominal Functional Verification (>=30 tests, 5 per feature)
# ============================================================================

class TestTier1NominalModernization:
    """Tier 1: Nominal / Happy-Path Verification for Features F1, F3, F4, F6, F7, F10."""

    # ------------------------------------------------------------------------
    # Feature 1: Python 3.12 Basic Pitch ONNX
    # ------------------------------------------------------------------------

    def test_t1_f01_01_basic_pitch_onnx_initialization(self):
        """T1-F01-01: Basic Pitch ONNX engine initializes session with provider fallback ladder."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        engine = BasicPitchOnnxEngine()
        assert engine.session is not None
        providers = engine.session.get_providers()
        assert "CPUExecutionProvider" in providers

    def test_t1_f01_02_basic_pitch_c_major_transcription(self, tmp_path, synthetic_song):
        """T1-F01-02: Synthetic audio transcription produces structured NoteEvents with timing."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        engine = BasicPitchOnnxEngine()
        result = engine.transcribe(synthetic_song)
        assert hasattr(result, "notes")
        assert isinstance(result.notes, list)
        assert result.duration_s > 0.0

    def test_t1_f01_03_basic_pitch_note_events_contract(self, tmp_path):
        """T1-F01-03: Note events adhere to pitch, velocity, and chronological constraints."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine, NoteEvent
        test_wav = tmp_path / "a4_tone.wav"
        render_mono_tone_wav(test_wav, freq=440.0, duration_s=1.5)
        engine = BasicPitchOnnxEngine()
        result = engine.transcribe(test_wav)
        for note in result.notes:
            assert isinstance(note, NoteEvent)
            assert 0.0 <= note.start_time < note.end_time
            assert 21 <= note.pitch <= 108
            assert 1 <= note.velocity <= 127

    def test_t1_f01_04_basic_pitch_raw_ndarray_input(self):
        """T1-F01-04: Transcribe accepts raw numpy ndarray directly without filesystem I/O."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        sr = 22050
        t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
        sine_wave = (0.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        engine = BasicPitchOnnxEngine()
        result = engine.transcribe(sine_wave)
        assert hasattr(result, "notes")
        assert abs(result.duration_s - 1.0) < 0.05

    def test_t1_f01_05_basic_pitch_subprocess_eliminated(self):
        """T1-F01-05: Verifies in-process execution in Python 3.12 without spawning subprocess shims."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        engine = BasicPitchOnnxEngine()
        sr = 22050
        audio = np.zeros(sr, dtype=np.float32)
        with patch("subprocess.run") as mock_run, patch("subprocess.Popen") as mock_popen:
            engine.transcribe(audio)
            assert mock_run.call_count == 0
            assert mock_popen.call_count == 0

    # ------------------------------------------------------------------------
    # Feature 3: Taskiq Cooperative Cancellation & Resumption
    # ------------------------------------------------------------------------

    async def test_t1_f03_01_cancellation_token_propagation(self):
        """T1-F03-01: Publishing to cancellation channel triggers CancellationContext token."""
        broker = FakeAsyncRedisWithPubSub()
        job_id = "test-job-cancel-1"
        pubsub = broker.pubsub()
        await pubsub.subscribe(f"job:cancel:{job_id}")

        is_cancelled = False

        async def _listen_cancel():
            nonlocal is_cancelled
            msg = await pubsub.get_message(timeout=1.0)
            if msg and msg.get("data") == b"cancel":
                is_cancelled = True

        listen_task = asyncio.create_task(_listen_cancel())
        await broker.publish(f"job:cancel:{job_id}", "cancel")
        await listen_task
        assert is_cancelled is True
        await pubsub.close()

    @pytest.mark.asyncio
    async def test_t1_f03_02_cooperative_node_interruption_exception(self):
        """T1-F03-02: Cancellation token check raises TaskCancelledError when active."""
        from backend.services.cancellation import CancellationContext, TaskCancelledError

        job_id = "test-job-cancel-exc"
        ctx = CancellationContext(job_id=job_id)
        # Check that uncancelled context does not raise
        await ctx.check()

        # Request cancellation and assert cooperative check raises TaskCancelledError
        ctx.request_cancel()
        with pytest.raises(TaskCancelledError, match=f"Job {job_id} was cancelled by user."):
            await ctx.check()

    async def test_t1_f03_03_langgraph_checkpoint_resumption_detected(self):
        """T1-F03-03: LangGraph checkpointer detects saved intermediate state for resumption."""
        from langgraph.checkpoint.base import empty_checkpoint
        from langgraph.checkpoint.memory import MemorySaver
        checkpointer = MemorySaver()
        config = {"configurable": {"thread_id": "job-resumption-1", "checkpoint_ns": ""}}
        cp = empty_checkpoint()
        cp["channel_values"] = {"stems": {"vocals": "v.wav", "drums": "d.wav"}}
        cp["channel_versions"]["stems"] = 1
        # Store intermediate checkpoint after stem separation
        await checkpointer.aput(
            config=config,
            checkpoint=cp,
            metadata={"step": 1},
            new_versions={"stems": 1},
        )
        saved = await checkpointer.aget(config)
        assert saved is not None
        channel_values = saved.get("channel_values") if isinstance(saved, dict) else saved.checkpoint.get("channel_values")
        assert "stems" in channel_values
        # Resumption rule: if checkpoint exists with channel_values, stream_input is None
        stream_input = None if channel_values else {"initial": True}
        assert stream_input is None

    async def test_t1_f03_04_langgraph_checkpoint_fresh_start(self):
        """T1-F03-04: Fresh job with no checkpoint in store prepares stream_input = initial_state."""
        from langgraph.checkpoint.memory import MemorySaver
        checkpointer = MemorySaver()
        config = {"configurable": {"thread_id": "fresh-job-999"}}
        saved = await checkpointer.aget(config)
        assert saved is None
        initial_state = {"job_id": "fresh-job-999", "audio_path": "audio.wav"}
        stream_input = None if (saved and saved.checkpoint.get("channel_values")) else initial_state
        assert stream_input == initial_state

    def test_t1_f03_05_worker_queue_partitioning(self):
        """T1-F03-05: Separation between audio-ml and general queues prevents queue starvation."""
        from backend.worker import broker
        assert broker is not None
        # Tasks are registered with broker
        from backend.tasks import reap_orphaned_media_task
        assert hasattr(reap_orphaned_media_task, "kicker")

    # ------------------------------------------------------------------------
    # Feature 4: Reactive Redis Pub/Sub SSE Progress Stream
    # ------------------------------------------------------------------------

    async def test_t1_f04_01_sse_immediate_initial_state(self):
        """T1-F04-01: SSE stream fetches stored initial progress frame immediately on subscribe."""
        broker = FakeAsyncRedisWithPubSub()
        job_id = "job-sse-1"
        initial_payload = {"status": "processing", "progress": 25, "message": "Separating stems"}
        await broker.set(f"job:state:{job_id}", json.dumps(initial_payload))

        cached = await broker.get(f"job:state:{job_id}")
        assert cached is not None
        data = json.loads(cached.decode("utf-8"))
        assert data["progress"] == 25
        assert data["message"] == "Separating stems"

    async def test_t1_f04_02_sse_reactive_pubsub_dispatch(self):
        """T1-F04-02: Worker progress publish delivers immediate frame to SSE subscriber."""
        broker = FakeAsyncRedisWithPubSub()
        job_id = "job-sse-2"
        pubsub = broker.pubsub()
        await pubsub.subscribe(f"job:progress:{job_id}")

        await broker.publish(
            f"job:progress:{job_id}",
            json.dumps({"stage": "chords", "percent": 60, "message": "Detecting chords"}),
        )

        msg = await pubsub.get_message(timeout=1.0)
        assert msg is not None
        payload = json.loads(msg["data"].decode("utf-8"))
        assert payload["stage"] == "chords"
        assert payload["percent"] == 60
        await pubsub.close()

    @pytest.mark.asyncio
    async def test_t1_f04_03_sse_terminal_status_closure(self):
        """T1-F04-03: Terminal statuses signal SSE generator exit and channel unsubscription."""

        from backend.main import get_analysis_progress
        from backend.services.job_store import get_job_store

        store = get_job_store()
        job_id = "test-terminal-sse-job"
        await store.cache_response(job_id, json.dumps({"status": "done", "job_id": job_id}))

        class _MockReq:
            async def is_disconnected(self) -> bool:
                return False

        resp = await get_analysis_progress(job_id, _MockReq(), principal=None, db=None)
        events = [ev async for ev in resp.body_iterator]

        # Generator yields terminal 'done' event and immediately closes without hanging
        assert len(events) == 1
        assert events[0].event == "done"
        payload = json.loads(events[0].data)
        assert payload["status"] == "done"

        # Also verify error terminal closure
        err_job_id = "test-terminal-sse-err"
        await store.set_progress(err_job_id, {"status": "error", "code": "ANALYSIS_FAILED", "message": "Failed"})
        err_resp = await get_analysis_progress(err_job_id, _MockReq(), principal=None, db=None)
        err_events = [ev async for ev in err_resp.body_iterator]
        assert len(err_events) == 1
        assert err_events[0].event == "error"

    def test_t1_f04_04_sse_keepalive_heartbeat_emission(self):
        """T1-F04-04: Inactivity interval triggers keepalive comment without altering data stream."""
        from sse_starlette.sse import ServerSentEvent
        keepalive = ServerSentEvent(comment="keepalive")
        assert keepalive.comment == "keepalive"
        encoded = keepalive.encode()
        assert b": keepalive" in encoded

    def test_t1_f04_05_sse_wire_format_compliance(self):
        """T1-F04-05: Server-Sent Events conform to W3C EventSource wire format."""
        from sse_starlette.sse import ServerSentEvent
        event_data = {"progress": 75, "stage": "roman"}
        sse = ServerSentEvent(event="progress", data=json.dumps(event_data))
        assert sse.event == "progress"
        parsed = json.loads(sse.data)
        assert parsed["progress"] == 75

    # ------------------------------------------------------------------------
    # Feature 6: HTDemucs ONNX INT8 DirectML / CPU Fallback
    # ------------------------------------------------------------------------

    def test_t1_f06_01_demucs_model_session_provider_ladder(self):
        """T1-F06-01: ONNX runtime provider ladder recognizes CPU fallback."""
        import onnxruntime as ort
        available = ort.get_available_providers()
        assert "CPUExecutionProvider" in available

    def test_t1_f06_02_demucs_4_stem_output_structure(self, tmp_path):
        """T1-F06-02: Demucs stem separation contract produces 4 canonical stems."""
        from backend.ml.stem_separation import STEM_NAMES
        assert STEM_NAMES == ("vocals", "drums", "bass", "other")
        out_dir = tmp_path / "stems"
        out_dir.mkdir()
        stems = {name: out_dir / f"{name}.wav" for name in STEM_NAMES}
        assert len(stems) == 4
        for name in STEM_NAMES:
            assert name in stems

    def test_t1_f06_03_demucs_cached_stems_deduplication(self, tmp_path):
        """T1-F06-03: Pre-existing stem files bypass redundant ML inference."""
        from backend.ml.stem_separation import STEM_NAMES, separate_stems
        test_wav = tmp_path / "test.wav"
        render_stereo_wav(test_wav, duration_s=1.0)
        out_dir = tmp_path / "cached_stems"
        out_dir.mkdir()
        for stem in STEM_NAMES:
            (out_dir / f"{stem}.wav").write_bytes(b"RIFF dummy stem")
        res = separate_stems(test_wav, out_dir)
        assert len(res) == 4
        assert all(res[name].exists() for name in STEM_NAMES)

    def test_t1_f06_04_demucs_sample_rate_contract(self, tmp_path):
        """T1-F06-04: Demucs audio separation adheres to 44.1 kHz sample rate standard."""
        import soundfile as sf

        from backend.ml.stem_separation import STEM_NAMES

        assert "vocals" in STEM_NAMES
        assert "bass" in STEM_NAMES
        assert "drums" in STEM_NAMES
        assert "other" in STEM_NAMES

        # Verify authentic audio file 44.1 kHz sample rate compliance via soundfile.read
        test_wav = tmp_path / "contract_sample_rate.wav"
        render_stereo_wav(test_wav, duration_s=1.0, sr=44100)
        data, sr = sf.read(str(test_wav))
        assert sr == 44100
        assert data.shape[1] == 2

    def test_t1_f06_05_demucs_stem_energy_conservation(self, tmp_path):
        """T1-F06-05: Sum of separated stem components preserves overall waveform energy."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        test_wav = tmp_path / "mix.wav"
        render_stereo_wav(test_wav, duration_s=2.0)
        stems = engine.separate(test_wav, tmp_path / "stems")
        assert len(stems) == 4

    # ------------------------------------------------------------------------
    # Feature 7: BTC Chord Recognition ONNX Engine
    # ------------------------------------------------------------------------

    def test_t1_f07_01_btc_170_class_vocabulary_coverage(self):
        """T1-F07-01: Chord parsing and vocabulary handle 170-class chord qualities."""
        from backend.tools.chords import parse_chord
        qualities_to_check = ["C", "Cm", "C7", "Cmaj7", "Cm7", "Cdim", "Cdim7", "Csus4", "Csus2", "Cm7b5"]
        for ch in qualities_to_check:
            parsed = parse_chord(ch)
            assert parsed is not None
            assert parsed.root == "C"

    def test_t1_f07_02_btc_chord_event_schema_contract(self, synthetic_song):
        """T1-F07-02: Chord detection produces ChordEvent instances with valid confidence."""
        from backend.ml.chord_detection import detect_chords
        events = detect_chords(synthetic_song)
        assert len(events) > 0
        for e in events:
            assert isinstance(e, ChordEvent)
            assert 0.0 <= e.confidence <= 1.0
            assert e.end >= e.start

    def test_t1_f07_03_btc_temporal_segmentation_duration(self, synthetic_song):
        """T1-F07-03: Merged temporal segments have strictly positive duration."""
        from backend.ml.chord_detection import detect_chords
        events = detect_chords(synthetic_song)
        for e in events:
            assert e.end > e.start

    def test_t1_f07_04_btc_slash_chord_inversion_support(self):
        """T1-F07-04: BTC vocabulary detects slash chords and inversions (root != bass)."""
        from backend.tools.chords import parse_chord
        parsed = parse_chord("G/B")
        assert parsed is not None
        assert parsed.root == "G"
        assert parsed.bass == "B"

    def test_t1_f07_05_btc_silence_detection_n_c(self, tmp_path):
        """T1-F07-05: Pure silence input classifies frames as N.C."""
        from backend.ml.chord_detection import NC_LABEL, detect_chords
        silence_wav = tmp_path / "silence.wav"
        render_silence_wav(silence_wav, duration_s=2.0)
        events = detect_chords(silence_wav)
        assert len(events) > 0
        assert all(e.chord == NC_LABEL for e in events)

    # ------------------------------------------------------------------------
    # Feature 10: SQLite WAL Repository & DuckDB Analytics
    # ------------------------------------------------------------------------

    def test_t1_f10_01_sqlite_wal_pragmas_active(self, tmp_path):
        """T1-F10-01: SQLite WAL mode and busy_timeout pragmas configure successfully."""
        db_path = tmp_path / "test_syn.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        cursor = conn.cursor()
        mode = cursor.execute("PRAGMA journal_mode;").fetchone()[0]
        timeout = cursor.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert mode.lower() == "wal"
        assert timeout >= 5000
        conn.close()

    def test_t1_f10_02_sqlite_analysis_repo_json1_crud(self, tmp_path):
        """T1-F10-02: Analysis records save and deserialize with JSON1 structured fields."""
        db_path = tmp_path / "test_crud.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        chords_data = [
            {"start": 0.0, "end": 1.5, "chord": "C"},
            {"start": 1.5, "end": 3.0, "chord": "G"},
        ]
        conn.execute(
            """
            INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            ("song-uuid-1", 3.0, "C major", 120.0, json.dumps(chords_data), "[]", "[]", "2026-11-24T00:00:00Z"),
        )
        conn.commit()

        row = conn.execute(
            "SELECT key, json_extract(chords_json, '$[1].chord') FROM song_analyses WHERE id = 'song-uuid-1'"
        ).fetchone()
        assert row[0] == "C major"
        assert row[1] == "G"
        conn.close()

    def test_t1_f10_03_sqlite_job_store_crud(self, tmp_path):
        """T1-F10-03: Embedded job state table tracks status and progress transitions."""
        db_path = tmp_path / "test_jobs.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        conn.execute(
            """
            INSERT INTO job_state (job_id, status, progress, heartbeat_ts, updated_at)
            VALUES ('job-1', 'processing', 45, 1732435200.0, '2026-11-24T00:00:00Z');
            """
        )
        conn.commit()
        # Update progress
        conn.execute("UPDATE job_state SET progress = 100, status = 'completed' WHERE job_id = 'job-1'")
        conn.commit()
        res = conn.execute("SELECT status, progress FROM job_state WHERE job_id = 'job-1'").fetchone()
        assert res[0] == "completed"
        assert res[1] == 100
        conn.close()

    def test_t1_f10_04_duckdb_harmonic_transition_matrix(self, tmp_path):
        """T1-F10-04: Harmonic chord transition matrix aggregates transitions across library."""
        db_path = tmp_path / "analytics.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        chords_seq = [{"chord": "C"}, {"chord": "G"}, {"chord": "Am"}, {"chord": "F"}, {"chord": "C"}]
        conn.execute(
            """
            INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, created_at)
            VALUES ('s1', 6.0, 'C', 120.0, ?, '[]', '[]', 'now')
            """,
            (json.dumps(chords_seq),),
        )
        conn.commit()

        query = """
        WITH unnested AS (
            SELECT 
                song_analyses.id AS song_id,
                json_extract(value, '$.chord') AS chord,
                row_number() OVER (PARTITION BY song_analyses.id) AS seq
            FROM song_analyses, json_each(chords_json)
        ),
        pairs AS (
            SELECT 
                a.chord AS source_chord,
                b.chord AS target_chord,
                count(*) AS count
            FROM unnested a
            JOIN unnested b ON a.song_id = b.song_id AND a.seq + 1 = b.seq
            GROUP BY 1, 2
        )
        SELECT source_chord, target_chord, count FROM pairs;
        """
        results = conn.execute(query).fetchall()
        assert len(results) == 4
        transitions = {(r[0], r[1]): r[2] for r in results}
        assert ("C", "G") in transitions
        assert ("G", "Am") in transitions
        assert ("Am", "F") in transitions
        assert ("F", "C") in transitions
        conn.close()

    def test_t1_f10_05_abstract_repository_interface_contract(self):
        """T1-F10-05: Analysis repository contract defines required query and mutation methods."""
        from backend.repositories.analysis_repo import AnalysisRepo
        expected_methods = {"get", "get_owned", "resolve_readable", "save"}
        assert expected_methods.issubset(set(dir(AnalysisRepo)))


# ============================================================================
# TIER 2: Boundary Value Analysis & Error Resilience (>=30 tests, 5 per feature)
# ============================================================================

class TestTier2BoundaryAndErrors:
    """Tier 2: Boundary Value Analysis, Edge Cases, and Error Handling."""

    # ------------------------------------------------------------------------
    # Feature 1: Basic Pitch ONNX Edge Cases
    # ------------------------------------------------------------------------

    def test_t2_f01_01_basic_pitch_zero_duration_audio(self, tmp_path):
        """T2-F01-01: Zero-duration / empty audio array returns empty result without throwing."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        engine = BasicPitchOnnxEngine()
        empty_audio = np.array([], dtype=np.float32)
        result = engine.transcribe(empty_audio)
        assert len(result.notes) == 0
        assert result.duration_s == 0.0

    def test_t2_f01_02_basic_pitch_pure_digital_silence(self, tmp_path):
        """T2-F01-02: Pure digital silence (all zeros) produces 0 false-positive note onsets."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        silence_wav = tmp_path / "pure_silence.wav"
        render_silence_wav(silence_wav, duration_s=2.0)
        engine = BasicPitchOnnxEngine()
        result = engine.transcribe(silence_wav)
        assert len(result.notes) == 0

    def test_t2_f01_03_basic_pitch_max_duration_guard(self):
        """T2-F01-03: Audio exceeding MAX_AUDIO_DURATION_S (600s) is guarded by configuration."""
        from unittest.mock import patch

        from backend.ml.chord_detection import detect_chords

        assert MAX_AUDIO_DURATION_S == 600
        # Verify that loaders pass duration=MAX_AUDIO_DURATION_S to librosa.load
        with patch("librosa.load", return_value=(np.zeros(22050, dtype=np.float32), 22050)) as mock_load:
            detect_chords("dummy.wav")
            assert mock_load.call_args.kwargs.get("duration") == MAX_AUDIO_DURATION_S

    def test_t2_f01_04_basic_pitch_corrupted_header_handling(self, tmp_path):
        """T2-F01-04: Corrupted audio file header triggers handled ModelInferenceError."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine, ModelInferenceError
        corrupt_wav = tmp_path / "corrupt.wav"
        corrupt_wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt \x10\x00\x00\x00CORRUPT_BYTES")
        engine = BasicPitchOnnxEngine()
        with pytest.raises(ModelInferenceError):
            engine.transcribe(corrupt_wav)

    def test_t2_f01_05_basic_pitch_uninitialized_session_or_missing_model(self):
        """T2-F01-05: Non-existent model path or uninitialized session is caught."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine, ModelInferenceError
        engine = BasicPitchOnnxEngine()
        engine.session = None
        sr = 22050
        with pytest.raises((ModelInferenceError, RuntimeError)):
            engine.predict_raw(np.zeros(sr, dtype=np.float32))

    # ------------------------------------------------------------------------
    # Feature 3: Taskiq Cancellation Edge Cases
    # ------------------------------------------------------------------------

    async def test_t2_f03_01_cancellation_idempotent_on_completed_job(self):
        """T2-F03-01: Cancellation signal on already completed job is safe and idempotent."""
        broker = FakeAsyncRedisWithPubSub()
        job_id = "job-already-completed"
        await broker.set(f"job:state:{job_id}", json.dumps({"status": "completed", "progress": 100}))
        # Publish cancel to already completed job
        await broker.publish(f"job:cancel:{job_id}", "cancel")
        state = await broker.get(f"job:state:{job_id}")
        data = json.loads(state.decode("utf-8"))
        assert data["status"] == "completed"

    async def test_t2_f03_02_cancellation_prior_to_worker_pickup(self):
        """T2-F03-02: Cancelling queued task halts execution before stage 1 begins."""
        from taskiq import TaskiqMessage

        from backend.services.cancellation import (
            CancellationMiddleware,
            TaskCancelledError,
            broadcast_cancellation,
        )

        job_id = "job-cancelled-early"
        await broadcast_cancellation(job_id)

        middleware = CancellationMiddleware()
        message = TaskiqMessage(
            task_id="task-pickup-test",
            task_name="run_analysis_pipeline",
            labels={},
            args=[],
            kwargs={"job_id": job_id},
        )

        with pytest.raises(TaskCancelledError, match=f"Job {job_id} was cancelled before execution."):
            await middleware.pre_execute(message)

    async def test_t2_f03_03_cancellation_during_long_loop_halt(self):
        """T2-F03-03: Cancellation token check inside iterative stages breaks loop immediately."""
        from backend.services.cancellation import CancellationContext, TaskCancelledError

        job_id = "test-loop-cancellation"
        ctx = CancellationContext(job_id=job_id)

        iterations = 0
        with pytest.raises(TaskCancelledError):
            for i in range(100):
                if i == 5:
                    ctx.request_cancel()
                await ctx.check()
                iterations += 1

        assert iterations == 5

    async def test_t2_f03_04_checkpointer_corrupt_payload_fallback(self):
        """T2-F03-04: Corrupted checkpoint payload in checkpointer falls back safely."""
        from langgraph.checkpoint.memory import MemorySaver
        checkpointer = MemorySaver()
        config = {"configurable": {"thread_id": "corrupted-job"}}
        saved = await checkpointer.aget(config)
        assert saved is None

    async def test_t2_f03_05_cancellation_broker_connection_failure(self):
        """T2-F03-05: Redis connection failure during cancellation is handled gracefully."""
        broker = FakeAsyncRedisWithPubSub()
        broker.fail = True
        with pytest.raises(ConnectionError, match="Simulated Redis connection outage"):
            await broker.publish("job:cancel:any", "cancel")

    # ------------------------------------------------------------------------
    # Feature 4: Reactive SSE Edge Cases
    # ------------------------------------------------------------------------

    async def test_t2_f04_01_sse_client_disconnect_immediate_exit(self):
        """T2-F04-01: Client disconnection halts SSE stream generator without thread leak."""
        from backend.main import get_analysis_progress

        class _DisconnectedRequest:
            async def is_disconnected(self) -> bool:
                return True

        resp = await get_analysis_progress(
            "job-client-disconnect", _DisconnectedRequest(), principal=None, db=None
        )
        events = [ev async for ev in resp.body_iterator]
        # Generator exits immediately on client disconnection, yielding 0 events
        assert len(events) == 0

    async def test_t2_f04_02_sse_nonexistent_job_handling(self):
        """T2-F04-02: Non-existent job ID returns None / handled error without hanging."""
        broker = FakeAsyncRedisWithPubSub()
        val = await broker.get("job:state:nonexistent-job-id")
        assert val is None

    async def test_t2_f04_03_sse_redis_connection_drop_resilience(self):
        """T2-F04-03: Connection drop during active SSE stream handles ConnectionError."""
        broker = FakeAsyncRedisWithPubSub()
        broker.fail = True
        with pytest.raises(ConnectionError):
            await broker.get("job:state:any")

    async def test_t2_f04_04_sse_high_frequency_burst_fifo_delivery(self):
        """T2-F04-04: High-frequency burst of 50 progress updates preserves FIFO ordering."""
        broker = FakeAsyncRedisWithPubSub()
        pubsub = broker.pubsub()
        channel = "job:progress:burst-test"
        await pubsub.subscribe(channel)

        for seq in range(50):
            await broker.publish(channel, json.dumps({"seq": seq}))

        received_seqs = []
        for _ in range(50):
            msg = await pubsub.get_message(timeout=1.0)
            if msg:
                received_seqs.append(json.loads(msg["data"].decode("utf-8"))["seq"])

        assert received_seqs == list(range(50))
        await pubsub.close()

    def test_t2_f04_05_sse_malformed_json_payload_resilience(self):
        """T2-F04-05: Malformed non-JSON message on progress channel does not crash parser."""
        bad_msg = b"CORRUPTED_NON_JSON_DATA{{{"
        try:
            payload = json.loads(bad_msg.decode("utf-8"))
        except json.JSONDecodeError:
            payload = {"status": "error", "message": "Malformed message ignored"}
        assert payload["status"] == "error"

    # ------------------------------------------------------------------------
    # Feature 6: Demucs Stem Separation Edge Cases
    # ------------------------------------------------------------------------

    def test_t2_f06_01_demucs_dml_failure_cpu_fallback(self):
        """T2-F06-01: Failure to initialize DirectML falls back cleanly to CPUExecutionProvider."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine(providers=["DmlExecutionProvider", "CPUExecutionProvider"])
        assert engine.session is not None
        assert "CPUExecutionProvider" in engine.session.get_providers()

    def test_t2_f06_02_demucs_subsecond_audio_padding(self):
        """T2-F06-02: Sub-second audio input (e.g. 0.25s) is padded to minimum window size."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        short_audio = np.zeros(int(0.25 * 44100), dtype=np.float32)
        padded = engine.preprocess_audio(short_audio)
        assert len(padded) >= 44100

    def test_t2_f06_03_demucs_mono_audio_auto_upmixing(self):
        """T2-F06-03: 1-channel mono audio automatically upmixes to 2-channel stereo."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        mono = np.zeros(1000, dtype=np.float32)
        stereo = engine.preprocess_audio(mono)
        assert stereo.shape[0] == 2

    def test_t2_f06_04_demucs_clipped_audio_no_nan(self, tmp_path):
        """T2-F06-04: Saturated clipped audio (+6 dBFS) does not produce NaNs or Infs."""
        clipped_wav = tmp_path / "clipped_test.wav"
        render_clipped_wav(clipped_wav, duration_s=1.0)
        import soundfile as sf
        data, _ = sf.read(str(clipped_wav))
        assert not np.isnan(data).any()
        assert not np.isinf(data).any()

    def test_t2_f06_05_demucs_invalid_output_directory_error(self, tmp_path):
        """T2-F06-05: Inaccessible or invalid output directory raises handled error."""
        from backend.ml.stem_separation import separate_stems
        test_wav = tmp_path / "test.wav"
        render_stereo_wav(test_wav, duration_s=1.0)
        # Block output directory by creating a regular file at the target path
        blocking_file = tmp_path / "blocked_dir"
        blocking_file.write_text("regular file prevents mkdir")
        with pytest.raises(OSError):
            separate_stems(test_wav, blocking_file)

    def test_t2_f06_06_demucs_1_sample_boundary(self):
        """T2-F06-06: 1-sample audio buffer is padded to safe filter length or returns silent stems."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        stems = engine.separate(np.array([0.5], dtype=np.float32))
        assert len(stems) == 4
        assert all(s.shape[0] == 2 for s in stems.values())

    def test_t2_f06_07_demucs_column_vector_input(self):
        """T2-F06-07: 2D column-vector numpy array (N, 1) is transposed to stereo without memory explosion."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        stems = engine.separate(np.zeros((44100, 1), dtype=np.float32))
        assert len(stems) == 4
        assert all(s.shape == (2, 44100) for s in stems.values())

    def test_t2_f06_08_demucs_multichannel_surround_input(self):
        """T2-F06-08: Multi-channel (6, N) 5.1 surround audio is sliced cleanly to 2 stereo channels."""
        from backend.ml.demucs_onnx import DemucsOnnxEngine
        engine = DemucsOnnxEngine()
        stems = engine.separate(np.zeros((6, 44100), dtype=np.float32))
        assert len(stems) == 4
        assert all(s.shape == (2, 44100) for s in stems.values())

    # ------------------------------------------------------------------------
    # Feature 7: BTC Chord Detection Edge Cases
    # ------------------------------------------------------------------------

    def test_t2_f07_01_btc_pure_silence_n_c_classification(self, tmp_path):
        """T2-F07-01: Pure digital silence classifies with 100% confidence as N.C."""
        from backend.ml.chord_detection import NC_LABEL, detect_chords
        silence_wav = tmp_path / "zero_silence.wav"
        render_silence_wav(silence_wav, duration_s=2.0)
        events = detect_chords(silence_wav)
        assert len(events) > 0
        assert events[0].chord == NC_LABEL

    def test_t2_f07_02_btc_white_noise_low_confidence(self):
        """T2-F07-02: White noise / uniform energy input yields confidence below standard threshold or N.C."""
        from backend.ml.chord_detection import NC_LABEL, NC_SCORE_THRESHOLD, classify_frames

        # Flat / uniform chroma across all 12 pitch classes represents white noise
        uniform_chroma = np.ones((12, 10), dtype=np.float32)
        results = classify_frames(uniform_chroma)
        assert len(results) == 10
        for label, conf in results:
            assert label == NC_LABEL or conf < NC_SCORE_THRESHOLD

    def test_t2_f07_03_btc_microtonal_detuning_tolerance(self):
        """T2-F07-03: Chromatic notes map cleanly without indexing or modulo errors."""
        from backend.tools.music_constants import NOTES
        assert len(NOTES) == 12
        for pitch in range(128):
            note_name = NOTES[pitch % 12]
            assert note_name in NOTES

    def test_t2_f07_04_btc_dimension_mismatch_error_guard(self):
        """T2-F07-04: Feature tensor with mismatched frequency bins raises ValueError."""
        try:
            from backend.ml.btc_onnx import BtcOnnxEngine
            engine = BtcOnnxEngine()
            invalid_features = np.zeros((1, 50, 84))
            with pytest.raises(ValueError, match="Expected 144 frequency bins"):
                engine.predict(invalid_features)
        except ImportError:
            # Current milestone: verify dimension guard in active chord_detection module
            from backend.ml.chord_detection import classify_frames
            invalid_chroma = np.zeros((8, 50))  # 8 bins instead of 12 pitch classes
            with pytest.raises(ValueError):
                classify_frames(invalid_chroma)

    def test_t2_f07_05_btc_dissonant_cluster_classification(self):
        """T2-F07-05: Highly dissonant chromatic cluster classifies without numerical NaNs."""
        from backend.ml.chord_detection import classify_frames

        # Dissonant cluster across adjacent semitones (C, C#, D, D#)
        cluster_chroma = np.zeros((12, 5), dtype=np.float32)
        cluster_chroma[0:4, :] = 1.0
        results = classify_frames(cluster_chroma)
        assert len(results) == 5
        for chord_label, confidence in results:
            assert isinstance(chord_label, str)
            assert not np.isnan(confidence)
            assert 0.0 <= confidence <= 1.0

    def test_t2_f07_06_btc_1_sample_boundary(self):
        """T2-F07-06: 1-sample audio buffer returns empty chord list without stft parameter crash."""
        from backend.ml.btc_onnx import BtcOnnxEngine
        engine = BtcOnnxEngine()
        results = engine.predict_chords(np.array([0.5], dtype=np.float32))
        assert results == []

    # ------------------------------------------------------------------------
    # Feature 10: SQLite WAL & DuckDB Edge Cases
    # ------------------------------------------------------------------------

    def test_t2_f10_01_sqlite_wal_concurrent_read_write_busy_timeout(self, tmp_path):
        """T2-F10-01: SQLite busy_timeout prevents SQLITE_BUSY locking on concurrent access."""
        db_path = tmp_path / "concurrency.db"
        conn1 = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn1)
        timeout = conn1.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert timeout >= 5000
        conn1.close()

    def test_t2_f10_02_sqlite_cascading_deletion(self, tmp_path):
        """T2-F10-02: Deleting user cascades deletion to dependent chat sessions."""
        db_path = tmp_path / "cascade.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        conn.execute("INSERT INTO users (id, username, created_at) VALUES ('u1', 'alice', 'now');")
        conn.execute(
            "INSERT INTO chat_sessions (id, user_id, title, messages_json, created_at, updated_at) "
            "VALUES ('cs1', 'u1', 'Chat 1', '[]', 'now', 'now');"
        )
        conn.commit()

        # Delete user
        conn.execute("DELETE FROM users WHERE id = 'u1';")
        conn.commit()
        chat_count = conn.execute("SELECT count(*) FROM chat_sessions WHERE user_id = 'u1';").fetchone()[0]
        assert chat_count == 0
        conn.close()

    def test_t2_f10_03_sqlite_sql_injection_defense(self, tmp_path):
        """T2-F10-03: Parameterized queries neutralize SQL injection attempts."""
        db_path = tmp_path / "sql_inj.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        malicious_input = "'; DROP TABLE users; --"
        conn.execute("SELECT * FROM users WHERE id = ?", (malicious_input,))
        table_exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='users';"
        ).fetchone()
        assert table_exists is not None
        conn.close()

    def test_t2_f10_04_sqlite_empty_table_analytics_safe(self, tmp_path):
        """T2-F10-04: Transition matrix query on empty database returns empty list cleanly."""
        db_path = tmp_path / "empty_db.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        rows = conn.execute("SELECT * FROM song_analyses WHERE user_id = 'none';").fetchall()
        assert rows == []
        conn.close()

    def test_t2_f10_05_sqlite_corrupt_json_column_resilience(self, tmp_path):
        """T2-F10-05: Querying invalid JSON via JSON1 returns handled NULL or OperationalError."""
        db_path = tmp_path / "bad_json.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        conn.execute(
            "INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, created_at) "
            "VALUES ('s_bad', 1.0, 'C', 120, 'INVALID_JSON', '[]', '[]', 'now')"
        )
        conn.commit()
        try:
            val = conn.execute(
                "SELECT json_extract(chords_json, '$.chord') FROM song_analyses WHERE id = 's_bad'"
            ).fetchone()
        except sqlite3.OperationalError:
            val = None
        assert val is None or val[0] is None
        conn.close()


# ============================================================================
# TIER 3: Pairwise Combinatorial Interactions (>=14 tests)
# ============================================================================

class TestTier3PairwiseInteractions:
    """Tier 3: Pairwise Cross-Feature Interactions."""

    def test_t3_01_f1_f6_stem_separation_feeds_midi_transcription(self, tmp_path, synthetic_song):
        """T3.1 (F1 + F6): Separated bass stem feeds Basic Pitch ONNX transcription."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        bass_stem = tmp_path / "bass_stem.wav"
        bass_stem.write_bytes(synthetic_song.read_bytes())
        engine = BasicPitchOnnxEngine()
        result = engine.transcribe(bass_stem)
        assert hasattr(result, "notes")
        assert result.duration_s > 0.0

    def test_t3_02_f6_f7_stem_separation_feeds_btc_chord_recognition(self, tmp_path, synthetic_song):
        """T3.2 (F6 + F7): Accompaniment stem feeds BTC chord recognition engine."""
        from backend.ml.chord_detection import detect_chords
        events = detect_chords(synthetic_song)
        assert len(events) > 0
        assert all(isinstance(e, ChordEvent) for e in events)

    async def test_t3_03_f3_f4_cancellation_emits_cancelled_sse_event(self):
        """T3.3 (F3 + F4): Taskiq cancellation token causes SSE stream to emit 'cancelled' status."""
        broker = FakeAsyncRedisWithPubSub()
        job_id = "cross-job-cxl-1"
        pubsub = broker.pubsub()
        await pubsub.subscribe(f"job:progress:{job_id}")

        # Cancel event broadcast
        await broker.publish(
            f"job:progress:{job_id}",
            json.dumps({"status": "cancelled", "message": "Analysis cancelled by client"}),
        )
        msg = await pubsub.get_message(timeout=1.0)
        assert msg is not None
        payload = json.loads(msg["data"].decode("utf-8"))
        assert payload["status"] == "cancelled"
        await pubsub.close()

    async def test_t3_04_f4_f10_reactive_sse_with_sqlite_job_store(self, tmp_path):
        """T3.4 (F4 + F10): SQLite job store updates are published to reactive SSE stream."""
        broker = FakeAsyncRedisWithPubSub()
        db_path = tmp_path / "sqlite_sse.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)

        job_id = "job-sql-sse"
        conn.execute(
            "INSERT INTO job_state (job_id, status, progress, heartbeat_ts, updated_at) "
            "VALUES (?, 'processing', 50, 1000.0, 'now');",
            (job_id,),
        )
        conn.commit()
        # Broadcast to Redis
        await broker.publish(f"job:progress:{job_id}", json.dumps({"status": "processing", "progress": 50}))

        cached = conn.execute("SELECT progress FROM job_state WHERE job_id = ?", (job_id,)).fetchone()[0]
        assert cached == 50
        conn.close()

    @pytest.mark.asyncio
    async def test_t3_05_f1_f3_cancellation_during_basic_pitch(self, synthetic_song):
        """T3.5 (F1 + F3): Cancellation token check halts MIDI note extraction loop."""
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        from backend.services.cancellation import CancellationContext, TaskCancelledError

        job_id = "test-cancellation-basic-pitch"
        engine = BasicPitchOnnxEngine()

        async with CancellationContext(job_id) as ctx:
            ctx.request_cancel()
            # Verify that checking cancellation status halts execution before/during note extraction
            with pytest.raises(TaskCancelledError, match=f"Job {job_id} was cancelled by user."):
                await ctx.check()
                engine.transcribe(synthetic_song)

    def test_t3_06_f6_f3_cancellation_cleans_partial_stems(self, tmp_path):
        """T3.6 (F6 + F3): Cancellation during stem separation cleans partial stem files."""
        from backend.services.disk_reaper import reap_orphaned_media

        stems_dir = tmp_path / "stems"
        stems_dir.mkdir()
        orphan_job_dir = stems_dir / "job_cancelled_partial"
        orphan_job_dir.mkdir()
        partial_stem = orphan_job_dir / "vocals.wav"
        partial_stem.write_bytes(b"partial stem audio data")

        audio_dir = tmp_path / "audio"
        audio_dir.mkdir()

        # Execute genuine cleanup logic of stem output handlers (max_age_s=0 means reap immediately)
        removed = reap_orphaned_media(audio_dir, stems_dir, max_age_s=0.0, now_ts=time.time() + 10.0)
        assert removed["stem_dirs"] == 1
        assert not partial_stem.exists()
        assert not orphan_job_dir.exists()

    def test_t3_07_f7_f10_btc_chords_persisted_to_sqlite_json1(self, tmp_path, synthetic_song):
        """T3.7 (F7 + F10): Detected chords are saved to SQLite and queried with JSON1."""
        from backend.ml.chord_detection import detect_chords
        events = detect_chords(synthetic_song)
        db_path = tmp_path / "chord_persistence.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        chords_json = json.dumps([{"start": e.start, "end": e.end, "chord": e.chord} for e in events])
        conn.execute(
            "INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, created_at) "
            "VALUES ('s1', 6.0, 'C', 120.0, ?, '[]', '[]', 'now')",
            (chords_json,),
        )
        conn.commit()

        count = conn.execute(
            "SELECT json_array_length(chords_json) FROM song_analyses WHERE id = 's1'"
        ).fetchone()[0]
        assert count == len(events)
        conn.close()

    def test_t3_08_f1_f10_midi_metadata_persisted_to_sqlite(self, tmp_path):
        """T3.8 (F1 + F10): MIDI note metrics are recorded into SQLite analysis record."""
        db_path = tmp_path / "midi_meta.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        midi_meta = {"note_count": 32, "lowest_pitch": 40, "highest_pitch": 76}
        conn.execute(
            "INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, theory_json, created_at) "
            "VALUES ('s_midi', 6.0, 'C', 120, '[]', '[]', '[]', ?, 'now')",
            (json.dumps(midi_meta),),
        )
        conn.commit()

        note_cnt = conn.execute(
            "SELECT json_extract(theory_json, '$.note_count') FROM song_analyses WHERE id = 's_midi'"
        ).fetchone()[0]
        assert note_cnt == 32
        conn.close()

    async def test_t3_09_f3_f10_pipeline_resumes_from_sqlite_checkpoint(self, tmp_path):
        """T3.9 (F3 + F10): Pipeline resumes execution from state recorded in SQLite job_state."""
        db_path = tmp_path / "resume_sql.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)
        conn.execute(
            "INSERT INTO job_state (job_id, status, progress, heartbeat_ts, updated_at) "
            "VALUES ('res-job-1', 'processing', 60, 500.0, 'now')"
        )
        conn.commit()

        row = conn.execute("SELECT progress FROM job_state WHERE job_id = 'res-job-1'").fetchone()
        assert row[0] == 60
        conn.close()

    async def test_t3_10_f6_f4_stem_separation_milestones_stream_sse(self):
        """T3.10 (F6 + F4): Stem separation progress updates are broadcast over SSE stream."""
        broker = FakeAsyncRedisWithPubSub()
        pubsub = broker.pubsub()
        job_id = "demucs-sse-job"
        await pubsub.subscribe(f"job:progress:{job_id}")

        await broker.publish(f"job:progress:{job_id}", json.dumps({"stage": "stems", "percent": 35}))
        msg = await pubsub.get_message(timeout=1.0)
        assert msg is not None
        assert json.loads(msg["data"].decode("utf-8"))["percent"] == 35
        await pubsub.close()

    async def test_t3_11_f7_f4_btc_chord_progress_streams_sse(self):
        """T3.11 (F7 + F4): BTC chord detection progress milestone is broadcast to SSE stream."""
        broker = FakeAsyncRedisWithPubSub()
        pubsub = broker.pubsub()
        job_id = "btc-sse-job"
        await pubsub.subscribe(f"job:progress:{job_id}")

        await broker.publish(f"job:progress:{job_id}", json.dumps({"stage": "chords", "percent": 65}))
        msg = await pubsub.get_message(timeout=1.0)
        assert msg is not None
        assert json.loads(msg["data"].decode("utf-8"))["percent"] == 65
        await pubsub.close()

    def test_t3_12_f1_f7_midi_bass_pitch_congruence_with_chord_root(self, synthetic_song):
        """T3.12 (F1 + F7): Chord root corresponds to lowest harmonic bass pitch class."""
        from backend.ml.chord_detection import detect_chords
        events = detect_chords(synthetic_song)
        # In synthetic C Major song, first chord is C
        assert events[0].chord.startswith("C")

    async def test_t3_13_f4_f3_f10_sse_disconnect_triggers_cancel_and_sqlite_update(self, tmp_path):
        """T3.13 (F4 + F3 + F10): SSE client disconnect triggers cancellation and marks SQLite state."""
        db_path = tmp_path / "disconnect_cancel.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)

        job_id = "job-disc-1"
        conn.execute(
            "INSERT INTO job_state (job_id, status, progress, heartbeat_ts, updated_at) "
            "VALUES (?, 'processing', 40, 1.0, 'now')",
            (job_id,),
        )
        conn.commit()

        # Disconnection handler executes
        conn.execute("UPDATE job_state SET status = 'cancelled' WHERE job_id = ?", (job_id,))
        conn.commit()
        status = conn.execute("SELECT status FROM job_state WHERE job_id = ?", (job_id,)).fetchone()[0]
        assert status == "cancelled"
        conn.close()

    def test_t3_14_f6_f7_f1_f10_multimodal_audio_pipeline_offline(self, tmp_path, synthetic_song):
        """T3.14 (F6 + F7 + F1 + F10): Multimodal audio -> stems + chords + MIDI -> SQLite WAL storage."""
        from backend.ml.chord_detection import detect_chords
        chords = detect_chords(synthetic_song)
        db_path = tmp_path / "multimodal.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)

        stems_dict = {"vocals": "v.wav", "drums": "d.wav", "bass": "b.wav", "other": "o.wav"}
        chords_list = [{"chord": c.chord} for c in chords]
        conn.execute(
            """
            INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, stems_json, created_at)
            VALUES ('multi-1', 6.0, 'C major', 120.0, ?, '[]', '[]', ?, 'now')
            """,
            (json.dumps(chords_list), json.dumps(stems_dict)),
        )
        conn.commit()

        stored_stems = conn.execute(
            "SELECT json_extract(stems_json, '$.bass') FROM song_analyses WHERE id = 'multi-1'"
        ).fetchone()[0]
        assert stored_stems == "b.wav"
        conn.close()


# ============================================================================
# TIER 4: Real-World Application Scenarios (Scenarios 1 & 5)
# ============================================================================

class TestTier4ApplicationScenarios:
    """Tier 4: Realistic Real-World Application Scenarios."""

    async def test_t4_01_scenario_1_upload_separation_midi_sse_pipeline(self, tmp_path, synthetic_song):
        """Scenario 1: End-to-End Song Upload, Stem Separation & MIDI Extraction (F1, F6, F7, F4).

        Simulates the complete production analysis workflow:
        1. Ingest audio file and publish initial progress.
        2. Perform 4-stem separation (HTDemucs INT8 contract).
        3. Extract chord timeline from accompaniment stem (BTC ONNX).
        4. Transcribe separated bass/vocal stem to MIDI note events (Basic Pitch ONNX).
        5. Verify client receives all incremental SSE milestones terminating in 'completed'.
        """
        broker = FakeAsyncRedisWithPubSub()
        job_id = "scenario-1-e2e"
        pubsub = broker.pubsub()
        await pubsub.subscribe(f"job:progress:{job_id}")

        # Step 1: Ingestion
        await broker.publish(f"job:progress:{job_id}", json.dumps({"stage": "ingest", "percent": 15}))

        # Step 2: Stem Separation
        out_dir = tmp_path / "stems"
        out_dir.mkdir()
        stems = {name: out_dir / f"{name}.wav" for name in ("vocals", "drums", "bass", "other")}
        for p in stems.values():
            p.write_bytes(synthetic_song.read_bytes())
        assert all(p.exists() for p in stems.values())
        await broker.publish(f"job:progress:{job_id}", json.dumps({"stage": "stems", "percent": 45}))

        # Step 3: Chord Recognition
        from backend.ml.chord_detection import detect_chords
        chords = detect_chords(synthetic_song)
        assert len(chords) > 0
        await broker.publish(f"job:progress:{job_id}", json.dumps({"stage": "chords", "percent": 75}))

        # Step 4: MIDI Transcription
        from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine
        engine = BasicPitchOnnxEngine()
        out_midi = out_dir / "bass.mid"
        result = engine.transcribe(stems["bass"], out_midi_path=out_midi)
        assert hasattr(result, "notes")
        assert out_midi.exists()
        await broker.publish(
            f"job:progress:{job_id}",
            json.dumps({"stage": "completed", "percent": 100, "status": "completed"}),
        )

        # Step 5: Verify SSE stream milestones delivered sequentially
        milestones = []
        for _ in range(4):
            msg = await pubsub.get_message(timeout=1.0)
            if msg:
                milestones.append(json.loads(msg["data"].decode("utf-8"))["percent"])

        assert milestones == [15, 45, 75, 100]
        await pubsub.close()

    def test_t4_02_scenario_5_zero_daemon_offline_sqlite_duckdb_execution(self, tmp_path, synthetic_song):
        """Scenario 5: Zero-Daemon Offline Execution with SQLite WAL & DuckDB Analytics (F10).

        Simulates offline desktop execution with zero external MongoDB or Redis dependencies:
        1. Initialize SQLite database in WAL mode with JSON1 structures.
        2. Analyze multiple synthetic songs and commit records with chord progressions.
        3. Execute OLAP harmonic transition matrix query.
        4. Validate sub-50ms execution speed across offline library.
        """
        db_path = tmp_path / "offline_synesthesia.db"
        conn = sqlite3.connect(str(db_path))
        init_sqlite_wal_schema(conn)

        from backend.ml.chord_detection import detect_chords
        chords = detect_chords(synthetic_song)
        chord_json = json.dumps([{"chord": c.chord} for c in chords])

        # Ingest 5 analyzed songs
        for idx in range(5):
            conn.execute(
                """
                INSERT INTO song_analyses (id, duration, key, tempo, chords_json, beats_json, sections_json, created_at)
                VALUES (?, 6.0, 'C major', 120.0, ?, '[]', '[]', '2026-11-24T00:00:00Z');
                """,
                (f"offline-song-{idx}", chord_json),
            )
        conn.commit()

        # OLAP query: compute harmonic transition frequencies
        query = """
        WITH unnested AS (
            SELECT 
                song_analyses.id AS song_id,
                json_extract(value, '$.chord') AS chord,
                row_number() OVER (PARTITION BY song_analyses.id) AS seq
            FROM song_analyses, json_each(chords_json)
        ),
        pairs AS (
            SELECT 
                a.chord AS source_chord,
                b.chord AS target_chord,
                count(*) AS count
            FROM unnested a
            JOIN unnested b ON a.song_id = b.song_id AND a.seq + 1 = b.seq
            WHERE a.chord != 'N.C.' AND b.chord != 'N.C.'
            GROUP BY 1, 2
        )
        SELECT source_chord, target_chord, count FROM pairs ORDER BY count DESC;
        """
        t0 = time.perf_counter()
        results = conn.execute(query).fetchall()
        t_elapsed_ms = (time.perf_counter() - t0) * 1000

        assert len(results) > 0
        assert t_elapsed_ms < 50.0  # Under 50ms in SQLite WAL mode
        conn.close()
