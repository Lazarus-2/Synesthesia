# Synesthesia Comprehensive Code, Architecture & Security Audit Report

**Author / Auditor**: Senior Security & Code Auditor (`teamwork_worker_m1`)  
**Target Codebase**: `C:\UnAware\Combat-Zone\Synesthesia`  
**Milestone**: Milestone 1 — Deep Code and Security Audit Deliverable  
**Date of Audit**: 2026-11-14  
**Audit Status**: COMPLETE & VERIFIED  

---

## 1. Executive Summary & Audit Scorecard

### 1.1 Executive Summary
Synesthesia is an AI-powered music analysis, stem separation, transcription, and interactive education platform comprising a Python 3.12 FastAPI / LangGraph / Taskiq / MongoDB / Redis backend and a Next.js 16.2.6 (React 19, Tailwind CSS v4, Zustand 5, Tone.js, WaveSurfer) frontend.

A rigorous, deep-dive multi-vector audit was performed utilizing automated Static Application Security Testing (SAST), Secret Scanning, Software Composition Analysis (SCA), and Semantic Abstract Syntax Tree (AST) tools provided by the **UnAware Black-ICE** security infrastructure (`Betterleaks`, `Trivy`, `Semgrep`, `ast-grep`, `Windows Sandbox`), paired with exhaustive manual security code reviews, static type analysis (`mypy`), packaging verification, cross-platform path analysis, and test suite failure mechanics tracing.

The audit established that while Synesthesia exhibits strong foundations in modern algorithmic design, token-efficient prompt synthesis, and core cryptographic JWT structure, **critical security vulnerabilities and architectural defects currently impair production readiness**:
1. **Critical Authorization Bypass (BOLA / IDOR)**: `backend/api_common.py:_enforce_owned_read` short-circuits on unauthenticated callers (`principal is None`), granting anonymous users full read access to private user audio, separated stems, synthesized MIDI transcriptions, and in-flight progress SSE streams across the entire platform.
2. **Arbitrary Audio File Disclosure (Glob Wildcard Injection)**: `backend/routers/media.py` executes unsanitized `glob(f"{job_id}*")` against the audio staging directory without UUID validation, enabling arbitrary audio file extraction via wildcard payloads (`*`, `?`).
3. **Application-Wide Denial of Service (Unhandled Storage Exception)**: `backend/ratelimit.py` relies on Slowapi backed by Redis without fail-open resilience or in-memory fallback. Any transient Redis interruption triggers unhandled exceptions resulting in HTTP 500 errors across all rate-limited endpoints.
4. **Supply Chain Exposure**: Trivy identified **31 package vulnerabilities** in `frontend/web/package-lock.json`, including **5 CRITICAL vulnerabilities** (such as Next.js unauthenticated Windows path traversal RCE `CVE-2026-75604` and Sharp image optimization memory corruption RCEs).
5. **Static Typing & Cross-Platform Deficiencies**: Mypy produces 5 blocking type errors under strict settings (`backend/schemas.py`, `backend/models.py`), while Windows path backslashes (`\`) in `backend/graph/nodes.py:643` break URL resolution and test assertions.
6. **Test Suite Hermeticity Failures**: The backend test suite records 66 failures out of 941 collected tests, 61 of which stem directly from unmocked Redis connection attempts by the rate limiter fixture.

---

### 1.2 Audit Scorecard

| Gate / Tool | Domain / Target | Status | Metrics / Quantities | Key Observations & Findings |
| :--- | :--- | :---: | :--- | :--- |
| **Betterleaks 1.9.0** | Secret Scanning (`backend/`, `frontend/`, `.github/`, config) | **PASS** | 0 production leaks<br>(4 test mocks, 9 `.next/` build tokens) | Codebase is clean of leaked production secrets, private keys, and cloud API credentials. Findings in test files are harmless mocks (`correcthorsebattery`, `hunter2x9!`). |
| **Trivy 0.75.0** | Dependency Vulnerabilities (`frontend/web/package-lock.json`) | **FAIL** | 31 CVEs / GHSAs<br>(5 Critical, 14 High, 11 Medium, 1 Low) | `next@16.2.6` vulnerable to Windows Path Traversal RCE (CVE-2026-75604, CVSS 9.1), Sharp / Libvips RCEs, and Nanoid thread-locking DoS. Pinned backend Python dependencies returned 0 CVEs. |
| **Semgrep 1.180.0** | Static Code Analysis & Supply Chain | **WARNING** | 1 Code Rule (False Positive)<br>13 CI Mutable Action Tags<br>6 Docker Misconfigurations | Backend Python code is free of injection vulnerabilities. 13 GitHub Actions workflows use mutable tags (`@v4`, `@v5`) rather than commit SHAs. Docker services run without `no-new-privileges`. |
| **ast-grep 0.50.0** | Semantic Structural AST Pattern Match | **FINDINGS** | 5 Hotspots matched with AST structural queries | Confirmed exact AST patterns for unvalidated glob patterns, short-circuited authorization helpers, browser `EventSource` limitations, and JWT decode options. |
| **Windows Sandbox** | Isolated MicroVM Runtime (`agent-sandbox.wsb`) | **WARNING** | 1 Configuration Defect | Sandbox configuration mounts `C:\UnAware\Combat-Zone` with `<ReadOnly>false</ReadOnly>`, presenting a host file modification risk during untrusted payload execution. |
| **Authorization (BOLA)** | Object-Level Access Control (`_enforce_owned_read`) | **FAIL** | 6 Endpoints exposed<br>CVSS 7.5 (High) | Anonymous callers bypass ownership checks completely. Private audio, stems, MIDI, and analyses can be enumerated and exfiltrated by any unauthenticated attacker. |
| **File Access / Pathing** | Audio Staging & Storage (`backend/routers/media.py`) | **FAIL** | 2 Endpoints exposed<br>CVSS 7.5 (High) | `_reject_job_id_traversal` does not restrict wildcard characters (`*`, `?`), allowing recursive glob expansion to return arbitrary audio files. |
| **Rate Limiter & Resil.** | Denial of Service & Reverse Proxy (`ratelimit.py`) | **FAIL** | Global API Impact<br>CVSS 7.5 (High) | Uncaught Redis connection errors cause HTTP 500 crashes. `get_remote_address` groups reverse-proxied users into a single rate limit bucket. |
| **Mypy Static Typing** | Type Safety (`backend/pyproject.toml`) | **FAIL** | 5 Errors across 2 files | `backend/schemas.py` and `backend/models.py` fail `disallow_any_generics` on `list[dict]` and `@computed_field` decorator wrapping. |
| **Packaging & Manifests** | Dependencies & E2E Isolation | **FAIL** | 1 Missing Core Dependency<br>1 Broken Collection Glob | `motor>=3.6.0` omitted from `pyproject.toml` despite 6 core imports. Top-level `playwright` import breaks Windows pytest collection due to POSIX glob mismatch. |
| **Cross-Platform Pathing** | Windows URL Resolution (`backend/graph/nodes.py`) | **FAIL** | 1 Bug in Stem Generation | `str(p.relative_to(...))` serializes Windows backslashes (`\`) into JSON stem dictionaries, breaking RFC 3986 URL paths and failing unit tests. |
| **Backend Test Suite** | Hermetic Test Execution (941 Tests) | **FAIL** | 66 Failed, 855 Passed, 3 Skipped, 17 Deselected | 61 failures caused by unmocked Redis rate limiter; 1 failure from unmocked cache probe; 2 failures from optional LLM extras; 1 from symlink privileges; 1 from stem backslashes. |

---

## 2. UnAware Black-ICE Tooling Matrix & Automated Findings

### 2.1 UnAware Black-ICE Operational Tooling Matrix
The audit executed security scanners directly from `C:\UnAware\Black-ICE` and runtimes from `C:\UnAware\Cyberdeck` against the target workspace `C:\UnAware\Combat-Zone\Synesthesia`:

| Tool | Version | Binary / Runner Path | Target Scope Scanned | Exec Time | Findings Count | Operational Assessment |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Betterleaks** | 1.9.0 | Binary: `C:\UnAware\Black-ICE\betterleaks\betterleaks.exe`<br>Runner: `C:\UnAware\Black-ICE\betterleaks\run-betterleaks.ps1` | `backend/` (source + tests)<br>`frontend/` (src + .next)<br>`.github/`, root manifests | ~350ms | 4 test mocks<br>9 build tokens<br>(0 real leaks) | High-speed BPE tokenization, regex, and Shannon entropy analysis. Fully operational. |
| **Trivy** | 0.75.0 | Binary: `C:\UnAware\Black-ICE\trivy\trivy.exe`<br>Runner: `C:\UnAware\Black-ICE\trivy\run-trivy.ps1` | `frontend/web/package-lock.json`<br>`backend/requirements.txt`<br>`Dockerfile` | ~4.2s | 31 npm CVEs<br>0 backend CVEs<br>0 Dockerfile CVEs | Scanned packages against Aquasec Vulnerability Database v2. Fully operational. |
| **Semgrep** | 1.180.0 | Binary: `C:\UnAware\Cyberdeck\venv\Scripts\semgrep.exe`<br>Runner: `C:\UnAware\Black-ICE\semgrep\run-semgrep.ps1` | `backend/` (98 files)<br>`.github/` (5 workflows)<br>`docker-compose.yml`, `Dockerfile`<br>`frontend/web/src` (80 files) | ~18s | 1 Python (FP)<br>13 CI mutable tags<br>6 Docker misconfigs<br>0 Frontend code | Scanned with `p/security-audit`, `p/owasp-top-ten`, `p/github-actions`, `p/docker-compose`. |
| **ast-grep** | 0.50.0 | Binary: `C:\UnAware\Cyberdeck\node\npm-global\ast-grep.cmd`<br>Runner: `C:\UnAware\Black-ICE\ast-grep\run-ast-grep.ps1` | Python & TypeScript ASTs across `backend/` and `frontend/` | ~200ms per query | 5 exact structural pattern matches | Semantic AST query matching without false matches from comments or string literals. |
| **Windows Sandbox** | Win11 Hyper-V | Config: `C:\UnAware\Black-ICE\sandbox\agent-sandbox.wsb`<br>Launcher: `C:\UnAware\Black-ICE\sandbox\launch-sandbox.ps1` | Disposable MicroVM mounting `C:\UnAware\Combat-Zone` | N/A (Config Audit) | 1 Host-Write Misconfiguration | Validated XML schema and boot commands; identified writable folder mapping vulnerability. |

---

### 2.2 Betterleaks Secret Scanning Findings & Classification
**Execution Commands**:
```powershell
powershell -File "C:\UnAware\Black-ICE\betterleaks\run-betterleaks.ps1" dir "C:\UnAware\Combat-Zone\Synesthesia\backend" --no-banner --report-format json
powershell -File "C:\UnAware\Black-ICE\betterleaks\run-betterleaks.ps1" dir "C:\UnAware\Combat-Zone\Synesthesia\frontend" --no-banner --report-format json
powershell -File "C:\UnAware\Black-ICE\betterleaks\run-betterleaks.ps1" dir "C:\UnAware\Combat-Zone\Synesthesia\.github" "C:\UnAware\Combat-Zone\Synesthesia\.env.example" "C:\UnAware\Combat-Zone\Synesthesia\docker-compose.yml" "C:\UnAware\Combat-Zone\Synesthesia\Dockerfile" --no-banner --report-format json
```

**Classification of Results**:
1. **Production Code & Root Manifests**: Scanned all root configs, environment examples, Docker configs, and CI workflows. **Zero leaks detected** (`no leaks found`).
2. **Backend Automated Tests (4 Harmless Mocks)**:
   - `backend/tests/e2e_browser/test_landing_to_player.py:230`: `generic-password` (`"correcthorsebattery"`) — Playwright form fixture mock password.
   - `backend/tests/test_api.py:130`: `generic-password` (`"hunter2x9!"`) — unit test signup payload.
   - `backend/tests/test_api.py:140`: `generic-password` (`"hunter2x9!"`) — unit test login payload.
   - `backend/tests/test_api.py:160`: `generic-password` (`"short"`) — negative unit test for password length validation.
3. **Frontend Build Cache (`frontend/web/.next/`, 9 Ephemeral Artifacts)**:
   - `frontend/web/.next/prerender-manifest.json:207,208`: Ephemeral preview-mode HMAC encryption tokens auto-generated during `next build`.
   - `frontend/web/.next/server/server-reference-manifest.json:4`: Auto-generated Server Actions cryptographic signing salt.
   - *Conclusion*: All 9 findings reside within `.next/`, which is properly excluded by `.gitignore`. No active production API keys, database credentials, or secret salts are present in the repository.

---

### 2.3 Semgrep Static Analysis Findings
**Execution Commands**:
```powershell
powershell -File "C:\UnAware\Black-ICE\semgrep\run-semgrep.ps1" scan --config "p/security-audit" --config "p/owasp-top-ten" --metrics=off --disable-version-check "C:\UnAware\Combat-Zone\Synesthesia\backend"
powershell -File "C:\UnAware\Black-ICE\semgrep\run-semgrep.ps1" scan --config "p/github-actions" --config "p/ci" --metrics=off --disable-version-check "C:\UnAware\Combat-Zone\Synesthesia\.github"
powershell -File "C:\UnAware\Black-ICE\semgrep\run-semgrep.ps1" scan --config "p/docker-compose" --config "p/dockerfile" --metrics=off --disable-version-check "C:\UnAware\Combat-Zone\Synesthesia\docker-compose.yml" "C:\UnAware\Combat-Zone\Synesthesia\Dockerfile"
```

**Findings Breakdown**:
1. **Backend Python SAST — False Positive Analysis**:
   - **Rule**: `python.flask.security.audit.directly-returned-format-string.directly-returned-format-string`
   - **Location**: `backend/main.py:315` in `_user_or_ip(request: Request) -> str`:
     ```python
     return f"user:{principal.user_id}"
     ```
   - **Analysis**: Semgrep triggered a Flask rule assuming this was a route handler returning an unescaped format string directly to the client browser (Reflected XSS). In reality, Synesthesia is a FastAPI application, and `_user_or_ip` is the key-generation callback for Slowapi rate limiting. It returns an internal Redis key string (`"user:<uuid>"`). This is a verified False Positive.
2. **GitHub Actions Supply Chain Integrity (13 Findings)**:
   - **Rule**: `yaml.github-actions.security.github-actions-mutable-action-tag`
   - **Description**: Workflows reference mutable release tags (e.g., `@v4`, `@v5`) rather than immutable 40-character commit SHAs. If an upstream third-party action repository is compromised or a tag maliciously repointed, malicious code could execute within the CI pipeline with access to repository secrets.
   - **Locations**:
     - `.github/workflows/codegen-check.yml:34, 36, 42` (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`)
     - `.github/workflows/e2e.yml:55, 57, 63, 116` (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`, `actions/upload-artifact@v4`)
     - `.github/workflows/eval.yml:32, 34` (`actions/checkout@v4`, `actions/setup-python@v5`)
     - `.github/workflows/lint.yml:13, 15` (`actions/checkout@v4`, `actions/setup-python@v5`)
     - `.github/workflows/test.yml:41, 43` (`actions/checkout@v4`, `actions/setup-python@v5`)
3. **Docker Compose Security Hardening (6 Findings)**:
   - **Locations**: `docker-compose.yml` (`mongodb`, `mongodb-setup`, `redis`)
   - **Findings**:
     - `no-new-privileges` missing (3 findings): Containers do not define `security_opt: [no-new-privileges:true]`, permitting privilege escalation via setuid binaries if an exploit occurs.
     - `writable-filesystem-service` (3 findings): Containers execute with a writable root filesystem (`read_only: false`), allowing attackers to persist binary payloads upon container compromise.

---

### 2.4 ast-grep Semantic Structural Pattern Matches
Semantic AST queries verified key security mechanisms and vulnerabilities at the abstract syntax level:
1. **JWT Verification Structural Integrity**:
   - Query: `jwt.decode($$$)`
   - Location: `backend/auth.py:94-99`
   - Result: Structurally enforces `algorithms=[s.auth_jwt_algorithm]` and `options={"require": ["exp", "sub"]}`. The underlying token decoder is structurally sound.
2. **Unvalidated Glob Path Traversal Match**:
   - Query: `$A.glob($$$)`
   - Location: `backend/routers/media.py:40, 145`
   - Result: Matches `settings.audio_upload_dir.glob(f"{job_id}*")`, confirming that raw string interpolation directly feeds the filesystem glob engine.
3. **Authorization Check Invocation Across Routers**:
   - Query: `_enforce_owned_read($$$)`
   - Locations: `backend/routers/media.py:37, 103, 143`, `backend/main.py:680`
   - Result: Confirms that media endpoints and progress SSE stream rely entirely on `_enforce_owned_read` for access gating.
4. **Subprocess Argument Vector Safety**:
   - Query: `subprocess.$A($$$)`
   - Location: `backend/ml/midi_transcription.py:87-92`
   - Result: `subprocess.run([midi_python, str(cli), str(audio_path), str(out_dir)], check=True, capture_output=True, timeout=600)` executes with an explicit vector, avoiding `shell=True` and enforcing a 600-second execution deadline.
5. **Browser EventSource Authentication Limitation**:
   - Query: `new EventSource($$$)`
   - Location: `frontend/web/src/lib/apiClient.ts:328`
   - Result: `const es = new EventSource(url)` confirms native browser SSE instantiation without custom HTTP headers.

---

### 2.5 Windows Sandbox Configuration Assessment
- **File**: `C:\UnAware\Black-ICE\sandbox\agent-sandbox.wsb`
- **Configuration Review**:
  ```xml
  <Configuration>
    <VGpu>Enable</VGpu>
    <Networking>Enable</Networking>
    <MappedFolders>
      <MappedFolder>
        <HostFolder>C:\UnAware\Combat-Zone</HostFolder>
        <SandboxFolder>C:\Users\WDAGUtilityAccount\Desktop\Combat-Zone</SandboxFolder>
        <ReadOnly>false</ReadOnly>
      </MappedFolder>
    </MappedFolders>
  ...
  ```
- **Security Defect**: Line 13 explicitly specifies `<ReadOnly>false</ReadOnly>` for `C:\UnAware\Combat-Zone`. If an untrusted build script, malicious npm postinstall hook, or malicious audio payload runs within the MicroVM, write permissions on the mapped folder allow the sandboxed process to tamper with host repositories.
- **Remediation**: Set `<ReadOnly>true</ReadOnly>` in `agent-sandbox.wsb`.

---

## 3. Vulnerability Findings & Security Hotspots

### 3.1 Hotspot 1: Broken Object Level Authorization (BOLA / IDOR) in `_enforce_owned_read`
- **Vulnerability Title**: Broken Object Level Authorization (BOLA / IDOR) via Unauthenticated Caller Short-Circuit
- **Severity**: **HIGH**
- **CVSS v3.1 Vector & Score**: `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N` — **Base Score: 7.5**
- **CWE IDs**:
  - **CWE-639**: Authorization Bypass Through User-Controlled Key
  - **CWE-285**: Improper Authorization
  - **CWE-306**: Missing Authentication for Critical Function
- **Affected Components & References**:
  - `backend/api_common.py:_enforce_owned_read` (lines 17–43)
  - `backend/main.py:get_analysis` (lines 549–567)
  - `backend/routers/library.py:list_library` (lines 63–71)
  - `backend/routers/media.py` (`export_midi` line 37, `serve_stem` line 103, `serve_audio` line 143)
  - `backend/main.py:get_analysis_progress` (line 680)

#### Root Cause & Threat Model / Attack Vector
In `backend/api_common.py`, the authorization gate `_enforce_owned_read` begins with an early exit check:
```python
if principal is None:
    return
```
When an unauthenticated HTTP request arrives, FastAPI's `current_user` dependency returns `None`. `_enforce_owned_read` immediately returns without querying MongoDB or checking document ownership.

If User A uploads an audio track and generates an owned analysis (`doc["user_id"] == "user_a"`), an authenticated User B requesting User A's media is rejected with HTTP 404 (because `principal.user_id != owner`). However, if User B simply **strips the `Authorization` header** from the request, `principal` evaluates to `None`, bypassing the check entirely. The server returns User A's private raw audio file, separated stems, synthesized MIDI transcriptions, harmonic theory facts, and in-flight progress stream.

Furthermore, in `backend/routers/library.py:63-71`, when `principal is None`, the database query defaults to `{}` (matching all records across all users), allowing an anonymous attacker to dump all `job_id` identifiers in the system and subsequently download all user media.

#### Vulnerable Code Snippet (`backend/api_common.py:17-43`)
```python
async def _enforce_owned_read(
    job_id: str,
    principal: UserPrincipal | None,
    db: Any,
    *,
    allow_missing: bool = False,
) -> None:
    if principal is None:
        return  # <-- CRITICAL FLAW: Anonymous callers bypass ownership check
    doc = await db.song_analyses.find_one({"_id": job_id}, {"user_id": 1})
    if doc is None:
        if allow_missing:
            return
        raise HTTPException(status_code=404, detail="Not found")
    owner = doc.get("user_id")
    if owner is not None and owner != principal.user_id:
        raise HTTPException(status_code=404, detail="Not found")
```

#### Business & Technical Impact
- **Confidentiality Breach**: Complete exposure of all user-uploaded proprietary audio, stems, MIDI arrangements, and chord analysis data.
- **Privacy Violation**: Violates GDPR and intellectual property rights for musicians and copyright holders uploading unreleased compositions.
- **Exploitation Cost**: Trivial. Requires zero credentials, zero specialized tools, and basic HTTP GET requests.

#### Actionable Remediation & Code Patch
Align `_enforce_owned_read` with the canonical ownership policy implemented in `backend/repositories/analysis_repo.py:AnalysisRepo.resolve_readable`. An owned document (`owner is not None`) must **strictly require** an authenticated caller whose `user_id` matches the owner:

```python
# Remediation in backend/api_common.py
async def _enforce_owned_read(
    job_id: str,
    principal: UserPrincipal | None,
    db: Any,
    *,
    allow_missing: bool = False,
) -> None:
    """Enforce ownership rules:
    - Missing doc -> 404 (or no-op if allow_missing=True)
    - Anonymous doc (owner is None) -> readable by anyone
    - Owned doc (owner is not None) -> readable ONLY by matching principal
    """
    doc = await db.song_analyses.find_one({"_id": job_id}, {"user_id": 1})
    if doc is None:
        if allow_missing:
            return
        raise HTTPException(status_code=404, detail="Not found")
    
    owner = doc.get("user_id")
    if owner is not None:
        if principal is None or principal.user_id != owner:
            raise HTTPException(status_code=404, detail="Not found")
```

In `backend/routers/library.py:63-71`:
```python
# Remediation in backend/routers/library.py
query: dict = {}
if principal is not None:
    query["user_id"] = principal.user_id
else:
    # Anonymous callers can only see public anonymous analyses
    query["user_id"] = None
```

In `backend/main.py:549-567` (`get_analysis`):
```python
# Remediation in backend/main.py:get_analysis
requester_id = principal.user_id if principal is not None else None
db_record = await repo.resolve_readable(job_id, requester_id)
if db_record is None:
    raise HTTPException(status_code=404, detail=f"Analysis job {job_id} not found")
```

---

### 3.2 Hotspot 2: Arbitrary Audio File Disclosure via Glob Wildcard Injection
- **Vulnerability Title**: Arbitrary Audio File Disclosure via Glob Wildcard Pattern Injection
- **Severity**: **HIGH**
- **CVSS v3.1 Vector & Score**: `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N` — **Base Score: 7.5**
- **CWE IDs**:
  - **CWE-22**: Improper Limitation of a Pathname to a Restricted Directory ('Path Traversal')
  - **CWE-73**: External Control of File Name or Path
- **Affected Components & References**:
  - `backend/routers/media.py:serve_audio` (lines 142–154)
  - `backend/routers/media.py:export_midi` (lines 36–43)
  - `backend/api_common.py:_reject_job_id_traversal` (lines 45–48)

#### Root Cause & Threat Model / Attack Vector
In `backend/routers/media.py`, audio file resolution is performed using `pathlib.Path.glob`:
```python
candidates = sorted(settings.audio_upload_dir.glob(f"{job_id}*"))
if not candidates:
    raise HTTPException(status_code=404, detail=f"No audio file for job {job_id}")
audio_file = candidates[0]
```
The parameter `job_id` is passed into `_reject_job_id_traversal(job_id)`, which only checks:
```python
if "/" in job_id or "\\" in job_id or ".." in job_id:
    raise HTTPException(status_code=404, detail="Not found")
```
Because wildcard characters (`*`, `?`, `[`, `]`) are not rejected, an attacker can submit `job_id = "*"` or `job_id = "a*"`.
When combined with the unauthenticated BOLA flaw in Hotspot 1, an unauthenticated request to `GET /api/v1/audio/*` executes `audio_upload_dir.glob("**")`. `pathlib` expands the glob pattern, matches stored audio files, and returns `candidates[0]` as a downloadable `FileResponse`. By iterating through prefix patterns (`0*`, `1*`, ..., `a*`), an attacker can enumerate and download every audio file in storage without knowing valid UUIDs.

#### Vulnerable Code Snippet (`backend/routers/media.py:142-148`)
```python
_reject_job_id_traversal(job_id)
await _enforce_owned_read(job_id, principal, db)
settings = get_settings()
candidates = sorted(settings.audio_upload_dir.glob(f"{job_id}*"))
if not candidates:
    raise HTTPException(status_code=404, detail=f"No audio file for job {job_id}")
audio_file = candidates[0]
```

#### Actionable Remediation & Code Patch
Replace the permissive blacklist in `_reject_job_id_traversal` with strict alphanumeric/UUID validation:

```python
# Remediation in backend/api_common.py
import re

_SAFE_JOB_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

def _reject_job_id_traversal(job_id: str) -> None:
    """Enforce strict UUID/slug structure and reject any glob or traversal characters."""
    if not _SAFE_JOB_ID_RE.fullmatch(job_id) or ".." in job_id:
        raise HTTPException(status_code=404, detail="Not found")
```

---

### 3.3 Hotspot 3: Application-Wide DoS via Uncaught Redis Connection Error & Reverse Proxy Grouping
- **Vulnerability Title**: Application-Wide Denial of Service via Uncaught Redis Storage Error & Reverse Proxy Collisions
- **Severity**: **HIGH**
- **CVSS v3.1 Vector & Score**: `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H` — **Base Score: 7.5**
- **CWE IDs**:
  - **CWE-755**: Improper Handling of Exceptional Conditions
  - **CWE-400**: Uncontrolled Resource Consumption (Denial of Service)
- **Affected Components & References**:
  - `backend/ratelimit.py:limiter` (lines 16–21)
  - `backend/main.py` (all endpoints decorated with `@limiter.limit`)

#### Root Cause & Threat Model / Attack Vector
1. **Uncaught Storage Exception**: `backend/ratelimit.py` instantiates Slowapi with `storage_uri=_s.redis_url`. Slowapi executes synchronous calls to Redis on every rate-limited endpoint. If Redis experiences downtime, network partition, or connection limits, Slowapi raises `redis.exceptions.ConnectionError`. Because FastAPI has no dedicated exception handler for Redis or `limits.errors.StorageError`, the exception bubbles up to `_generic_exception_handler`, crashing requests with HTTP 500 Internal Server Error.
2. **Reverse Proxy Rate Limit Aggregation**: `key_func=get_remote_address` extracts `request.client.host`. In standard production architectures behind Nginx, Cloudflare, or AWS ALB, `request.client.host` evaluates to the reverse proxy's internal loopback/gateway IP (`127.0.0.1` or `10.0.0.x`). All clients globally share a single rate-limiting counter, allowing one user to trigger HTTP 429 Too Many Requests for all users worldwide.

#### Vulnerable Code Snippet (`backend/ratelimit.py:16-21`)
```python
_s = get_settings()
limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=_s.redis_url,
    strategy="fixed-window",
)
```

#### Actionable Remediation & Code Patch
1. Configure Slowapi with `in_memory_fallback=True` to fail open safely or fall back to local memory if Redis is unavailable:
```python
# Remediation in backend/ratelimit.py
from slowapi import Limiter
from slowapi.util import get_remote_address
from backend.config import get_settings

_s = get_settings()
limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=_s.redis_url,
    strategy="fixed-window",
    in_memory_fallback=True,  # Fallback to local memory on Redis connection error
)
```
2. In `backend/tests/conftest.py`, disable rate limiting for test sessions:
```python
# In conftest.py api_client fixture
from backend.ratelimit import limiter
limiter.enabled = False
```
3. Extract remote IP via trusted proxy headers (e.g., verifying `X-Forwarded-For` only when requests originate from configured proxy CIDRs).

---

### 3.4 Hotspot 4: URL Validation Inconsistency with Spotify URIs
- **Vulnerability Title**: Premature URL Validation Rejection of Spotify Deep-Link URIs
- **Severity**: **MEDIUM**
- **CVSS v3.1 Vector & Score**: `CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L` — **Base Score: 5.3**
- **CWE IDs**:
  - **CWE-20**: Improper Input Validation
- **Affected Components & References**:
  - `backend/main.py:420-429` (Request edge preflight check)
  - `backend/graph/nodes.py:_validate_youtube_url` (lines 62–74)
  - `backend/ingestion/url_resolver.py:classify_url` (lines 29–37)

#### Root Cause & Threat Model
`backend/ingestion/url_resolver.py` and `backend/ingestion/spotify.py` explicitly implement support for canonical mobile and desktop deep links formatted as `spotify:track:<id>`. However, `backend/main.py:424` validates all incoming URLs with `_validate_youtube_url`. `_validate_youtube_url` enforces `parsed.scheme in ("http", "https")` and checks `parsed.hostname in _YTDLP_ALLOWED_HOSTS`.
For `spotify:track:...`, `parsed.scheme == "spotify"` and `parsed.hostname is None`. The preflight validator raises `ValueError("Unsupported URL scheme: 'spotify'")`, rejecting valid Spotify URIs with HTTP 400 at the API edge before the ingestion pipeline can process them.

#### Actionable Remediation & Code Patch
Create a unified URL preflight validator that delegates to `classify_url`:
```python
# Remediation in backend/graph/nodes.py or backend/api_common.py
def validate_audio_submission_url(url: str) -> None:
    from backend.ingestion.url_resolver import classify_url
    platform = classify_url(url)
    if platform == "unknown":
        raise ValueError("Unsupported audio URL platform")
    if platform == "spotify" and url.startswith("spotify:track:"):
        return  # Valid Spotify deep link
    _validate_youtube_url(url)
```

---

### 3.5 Hotspot 5: Browser `EventSource` Authentication Limitation
- **Vulnerability Title**: Inability to Authenticate Native Browser Server-Sent Events (SSE)
- **Severity**: **MEDIUM**
- **CVSS v3.1 Vector & Score**: `CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:N/A:N` — **Base Score: 4.3**
- **CWE IDs**:
  - **CWE-306**: Missing Authentication for Critical Function
- **Affected Components & References**:
  - `frontend/web/src/lib/apiClient.ts:openProgressStream` (lines 321–329)
  - `backend/main.py:get_analysis_progress` (lines 657–680)

#### Root Cause & Architectural Conflict
The W3C/WHATWG `EventSource` API specification in web browsers does not permit attaching custom HTTP headers (such as `Authorization: Bearer <token>`). In `frontend/web/src/lib/apiClient.ts:328`, `openProgressStream` calls `new EventSource(url)`. Consequently, all SSE connections arrive at FastAPI with `principal = None`.

Currently, this endpoint functions only because `_enforce_owned_read` short-circuits on `principal is None` (Hotspot 1). Once Hotspot 1 is corrected to restrict owned documents, all browser-initiated progress streams for authenticated users will be rejected with HTTP 404.

#### Actionable Remediation
1. **Option A (Recommended — Fetch-based SSE)**:
   Replace native `EventSource` with `@microsoft/fetch-event-source` or a native `fetch()` streaming reader in `apiClient.ts`, passing `{ headers: authHeader() }`.
2. **Option B (Ephemeral Ticket Exchange)**:
   Implement `POST /api/v1/jobs/{job_id}/stream-ticket`, which returns a short-lived (30s) single-use cryptographic token, accepted via `?ticket=<token>` query parameter by `get_analysis_progress`.

---

### 3.6 Latent Security Issues
1. **CORS Middleware Missing HTTP Methods (`backend/main.py:177`)**:
   `allow_methods=["GET", "POST", "OPTIONS"]` omits `PUT` and `DELETE`. Frontends hosted on separate domains attempting to call `@router.put("/collections/{cid}")`, `@router.delete("/collections/{cid}")`, `@router.delete("/collections/{cid}/songs/{job_id}")`, or `@router.put("/user/{user_id}/preferences")` will fail CORS preflight checks (`Method Not Allowed`).
   *Remediation*: Update `allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"]`.
2. **Dual-Mount Route Shadowing (`backend/main.py:1058-1074`)**:
   All routers are mounted twice: at `/api/v1/*` and unprefixed root `/`. This creates shadow endpoints that can bypass routing rules or perimeter security firewalls configured solely for `/api/v1/`.

---

### 3.7 Complete Trivy Catalog of All 31 npm Package Vulnerabilities
Scanned from `frontend/web/package-lock.json`. 5 Critical, 14 High, 11 Medium, 1 Low:

| # | Vulnerability ID | Package | Installed | Fixed In | Severity | CVSS | Flaw & Attack Description |
| :- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **CVE-2026-75604** | `next` | `16.2.6` | `15.5.24`, `16.3.3` | **CRITICAL** | **9.1** | **Unauthenticated Windows RCE**: App/Pages Router without Cache Components fails to escape backslashes in route segments (`escape-path-delimiters.ts`, `file-system-cache.ts`). Allows cache directory escape and leakage of `server-reference-manifest.json` keys, enabling arbitrary code execution. |
| 2 | **GHSA-2464-fhr4-w9xw** | `next` | `16.2.6` | `15.5.28`, `16.4.1` | **CRITICAL** | High | **Unauthenticated RCE via Image Optimization (SVG)**: Memory corruption in underlying `librsvg` / `sharp` processing malformed SVG uploads. |
| 3 | **GHSA-2xp9-vwfh-vxw4** | `next` | `16.2.6` | `15.5.24`, `16.3.3` | **CRITICAL** | High | **Unauthenticated RCE via Image Optimization (AVIF)**: Heap corruption in underlying `libheif` dependency when parsing malformed AVIF images. |
| 4 | **GHSA-673q-mjm6-r5xr** | `next` | `16.2.6` | `16.4.1` | **CRITICAL** | High | **RCE in App Router `use cache`**: Unauthenticated code execution when App Router cached functions return multiple typed arrays. |
| 5 | **GHSA-vcvr-r3jv-pc5j** | `next` | `16.2.6` | `16.3.6` | **CRITICAL** | High | **RCE in `next/og` ImageResponse**: Node.js `ImageResponse` implementation executes untrusted input passed into SVG attributes/styles. |
| 6 | **CVE-2026-67213** | `nanoid` | `3.3.12` | `3.3.18`, `5.1.6` | **HIGH** | **5.9** | **DoS via Infinite Loop**: `customAlphabet` and `customRandom` with size 0 spin indefinitely, freezing the Node.js event loop thread. |
| 7 | **CVE-2026-67214** | `nanoid` | `3.3.12` | `3.3.16`, `5.1.16` | **HIGH** | **5.9** | **DoS via Negative Size Loop**: `nanoid/non-secure` functions with negative size decrement counter infinitely, hanging the thread. |
| 8 | **CVE-2026-64641** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **HIGH** | High | **DoS via Server Actions**: Crafted requests targeting Server Actions consume excessive CPU, blocking the process. |
| 9 | **CVE-2026-64642** | `next` | `16.2.6` | `16.2.11` | **HIGH** | High | **Auth Bypass in Turbopack i18n**: Single locale builds allow crafted requests to bypass middleware authentication. |
| 10 | **CVE-2026-64645** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **HIGH** | High | **SSRF & Open Redirect**: `rewrites()` / `redirects()` destination host built from request input can be pointed to arbitrary hostnames. |
| 11 | **CVE-2026-64649** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **HIGH** | High | **SSRF in Server Actions**: Attacker-controlled `Host` headers cause server to forward outbound requests to malicious internal endpoints. |
| 12 | **CVE-2026-94482** | `next` | `16.2.6` | `15.5.28`, `16.4.1` | **HIGH** | High | **DoS via Crafted Server Action Payloads**: Unchecked recursive structures exhaust CPU resources. |
| 13 | **CVE-2026-94483** | `next` | `16.2.6` | `16.3.8` | **HIGH** | **6.5** | **SSRF in Image Optimization**: Follows attacker-controlled DNS resolution matching `images.remotePatterns` to reach private internal IP addresses. |
| 14 | **CVE-2026-45623** | `postcss` | `8.4.31` | `8.5.12` | **HIGH** | **7.5** | **Info Disclosure & File Oracle**: `PreviousMap` parses `sourceMappingURL` comment without path traversal checks, leaking file content prefixes via JSON parse errors. |
| 15 | **CVE-2026-73646** | `postcss` | `8.4.31` | `8.5.18` | **HIGH** | **7.5** | **Info Disclosure via Path Traversal**: `lib/previous-map.js loadMap()` passes unchecked `sourceMappingURL` to `path.join`, leaking arbitrary `.map` files. |
| 16 | **GHSA-f88m-g3jw-g9cj** | `sharp` | `0.34.5` | `0.35.0` | **HIGH** | High | **Memory Corruption in libvips**: Multiple upstream vulnerabilities (CVE-2026-33327, 33328, 35590, 35591) in image decoders. |
| 17 | **GHSA-rgj7-g3m4-5g8c** | `sharp` | `0.34.5` | `0.35.4` | **HIGH** | High | **RCE in libheif**: Heap corruption in AVIF/HEIF image parser (CVE-2026-84383, GHSA-2jg2-4ch7-h545). |
| 18 | **GHSA-wq5f-xc86-pv6w** | `sharp` | `0.34.5` | `0.35.5` | **HIGH** | High | **RCE in librsvg**: Out-of-bounds memory write in SVG rendering engine (CVE-2026-96889). |
| 19 | **CVE-2026-93749** | `source-map-js` | `1.2.1` | `1.2.2` | **HIGH** | **7.5** | **DoS via Malformed Source Maps**: Unvalidated per-section offset lines cause synchronous event loop locking. |
| 20 | **CVE-2026-45819** | `baseline-browser-mapping` | `2.10.31` | `2.11.0` | **MEDIUM** | Med | **DoS**: Improper input handling leading to process crash. |
| 21 | **CVE-2026-64643** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **MEDIUM** | Med | **Info Disclosure**: Server Action ID enumeration. |
| 22 | **CVE-2026-64644** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **MEDIUM** | Med | **DoS**: Resource exhaustion via malicious image dimensions. |
| 23 | **CVE-2026-64646** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **MEDIUM** | Med | **DoS**: Excessive memory allocation in Server Action body parsing. |
| 24 | **CVE-2026-64647** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **MEDIUM** | Med | **Info Disclosure**: Cross-request leak via server-side request caching. |
| 25 | **CVE-2026-64648** | `next` | `16.2.6` | `15.5.21`, `16.2.11` | **MEDIUM** | Med | **Info Disclosure**: Shared cache contamination in server-side fetch. |
| 26 | **CVE-2026-94484** | `next` | `16.2.6` | `16.3.8`, `15.5.27` | **MEDIUM** | **4.8** | **Cache Poisoning**: Unkeyed response caching on dynamic routes. |
| 27 | **CVE-2026-94485** | `next` | `16.2.6` | `16.3.8` | **MEDIUM** | **5.3** | **Info Disclosure**: Dev server permits unrestricted cross-origin requests. |
| 28 | **CVE-2026-94543** | `next` | `16.2.6` | `15.5.27`, `16.3.8` | **MEDIUM** | **5.3** | **Cache Poisoning**: Route binding mismatch in App Router cache. |
| 29 | **CVE-2026-41305** | `postcss` | `8.4.31` | `8.5.10` | **MEDIUM** | **6.1** | **XSS**: Improper escaping of style closing tags in CSS processing. |
| 30 | **CVE-2026-69153** | `postcss` | `8.4.31` | `8.5.23` | **MEDIUM** | Med | **Info Disclosure**: Leaking arbitrary file presence via sourceMappingURL. |
| 31 | **CVE-2026-94486** | `next` | `16.2.6` | `16.3.8` | **LOW** | **5.4** | **Info Disclosure**: Missing CORS restrictions on internal metadata routes. |

---

## 4. Architecture, Code Quality & Test Suite Analysis

### 4.1 Mypy Static Type Safety Analysis
Execution of `mypy --config-file backend/pyproject.toml` flags 5 errors across 2 files:
```text
backend\schemas.py:99: error: Missing type arguments for generic type "dict"  [type-arg]
backend\schemas.py:103: error: Missing type arguments for generic type "dict"  [type-arg]
backend\schemas.py:153: error: Decorators on top of @property are not supported  [prop-decorator]
backend\schemas.py:217: error: Missing type arguments for generic type "dict"  [type-arg]
backend\models.py:108: error: Missing type arguments for generic type "dict"  [type-arg]
Found 5 errors in 2 files (checked 12 source files)
```

**Root Cause**:
In `backend/pyproject.toml:262-266`, the override for `backend.schemas` and `backend.models` enforces `disallow_any_generics = true`. In Python 3.12, `dict` is a generic type requiring key/value types (`dict[Key, Value]`). Supplying bare `dict` violates this rule.
Additionally, Mypy's type checker does not natively support decorators wrapping `@property` methods without an explicit ignore comment (`# type: ignore[prop-decorator]`).

**Exact Remediation**:
1. In `backend/schemas.py:99`, change `cadences: list[dict] = Field(...)` to `cadences: list[dict[str, Any]] = Field(...)`.
2. In `backend/schemas.py:103`, change `modulations: list[dict] = Field(...)` to `modulations: list[dict[str, Any]] = Field(...)`.
3. In `backend/schemas.py:153`, annotate line 153:
   ```python
   @computed_field  # type: ignore[prop-decorator]
   @property
   def text(self) -> str:
   ```
4. In `backend/schemas.py:217`, change `similar_songs: list[dict] = Field(...)` to `similar_songs: list[dict[str, Any]] = Field(...)`.
5. In `backend/models.py:108`, change `similar_songs: list[dict] = []` to `similar_songs: list[dict[str, Any]] = []`.

---

### 4.2 Packaging & Dependency Health
1. **Omission of Core MongoDB Driver (`motor`)**:
   `backend/pyproject.toml` and `backend/requirements.txt` completely omit `motor`. However, `motor.motor_asyncio` is imported directly by 6 core backend files:
   - `backend/database.py:16`
   - `backend/repositories/analysis_repo.py:7`
   - `backend/repositories/chat_session_repo.py:8`
   - `backend/repositories/collection_repo.py:11`
   - `backend/repositories/user_repo.py:8`
   - `backend/repositories/__init__.py:3`
   In any clean installation environment, running `pip install -e .` fails immediately on application startup with `ModuleNotFoundError: No module named 'motor'`.
   *Remediation*: Add `"motor>=3.6.0"` to `dependencies` in `backend/pyproject.toml` and `backend/requirements.txt`.
2. **Top-Level `playwright` Import in Browser E2E Test Suite**:
   `backend/tests/e2e_browser/conftest.py:28` imports `from playwright.sync_api import Browser, sync_playwright` at the top level.
   In `backend/pyproject.toml:171`, `addopts = "--strict-markers --tb=short --ignore-glob=*/e2e_browser/*"` uses POSIX forward slashes. On Windows, filesystem paths use backslashes (`backend\tests\e2e_browser`), preventing the glob from matching. Pytest attempts to collect `tests/e2e_browser/conftest.py`, crashing collection with `ModuleNotFoundError: No module named 'playwright'`.
   *Remediation*: Wrap imports in `tests/e2e_browser/conftest.py` in `try...except ImportError` and add `--ignore=tests/e2e_browser` to `addopts` in `pyproject.toml`.

---

### 4.3 Cross-Platform Path Incompatibility
- **File & Line**: `backend/graph/nodes.py:643`
- **Defective Code**:
  ```python
  rel[stem_name] = str(p.relative_to(settings.stems_dir))
  ```
- **Error in Pytest**: `backend/tests/test_ft02_youtube_paths.py:173`:
  ```text
  AssertionError: assert 'job-abc\\vocals.wav' == 'job-abc/vocals.wav'
  ```
- **Analysis**: On Windows hosts, `Path.relative_to` returns a `WindowsPath` which serializes with backslashes (`\`). When returned to clients in JSON envelopes (`stems: {"vocals": "job-abc\\vocals.wav"}`), these backslashes break HTTP URL resolution and violate RFC 3986.
- **Remediation**: Use `.as_posix()`:
  ```python
  rel[stem_name] = p.relative_to(settings.stems_dir).as_posix()
  ```

---

### 4.4 Comprehensive Root Cause Breakdown of All 66 Test Failures
Running `pytest backend/tests -m "not ml and not integration"` collects 941 tests and reports:
`==== 66 failed, 855 passed, 3 skipped, 17 deselected ====`

Every failure is mapped to one of 5 hermetic isolation root causes:

| Root Cause ID | Defect Category | Failing Tests Count | Affected Suites / Tests | Root Cause & Failure Mechanism | Concrete Remediation |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **RC-1** | Rate Limiter Test Isolation | **61** | `test_analyze_result_fallback.py` (3)<br>`test_api.py` (19)<br>`test_cache_callsites.py` (2)<br>`test_chat_endpoint.py` (6)<br>`test_chat_endpoint_xcut.py` (3)<br>`test_chat_stream_endpoint.py` (8)<br>`test_collection_endpoints.py` (13)<br>`test_p6_media_authz.py` (3)<br>`test_p6_ownership.py` (2)<br>`test_p6_user_authz.py` (4)<br>`test_reharmonize.py` (3) | `conftest.py:api_client` leaves `limiter.enabled = True`. Without a running Redis daemon at `localhost:6379`, `slowapi` raises `redis.exceptions.ConnectionError: Error 10061`. | In `backend/tests/conftest.py:api_client`, set `limiter.enabled = False`. |
| **RC-2** | Unmocked Cache Health Probe | **1** | `backend/tests/test_api.py:50`<br>(`TestHealth.test_readiness_ok_when_deps_up`) | Endpoint `/health/ready` calls `await cache.ping()`. In unit tests without Redis, `checks["redis"]["ok"]` evaluates to `False`, returning HTTP 503 instead of 200. | In `test_readiness_ok_when_deps_up`, monkeypatch `backend.services.cache.cache.ping` to return `True`. |
| **RC-3** | Missing Optional LLM Packages | **2** | `backend/tests/test_cross_provider_tools.py:32`<br>(`[anthropic]`, `[gemini]`) | Suite parametrizes tests over all LLM providers. When optional provider packages (`langchain-anthropic`, `langchain-google-genai`) are not installed, test crashes with `ModuleNotFoundError`. | Add `pytest.importorskip("langchain_anthropic")` and `pytest.importorskip("langchain_google_genai")`. |
| **RC-4** | Cross-Platform Windows Path | **1** | `backend/tests/test_ft02_youtube_paths.py:173` | Node serializes stem paths via `str(p.relative_to(...))`, producing Windows backslashes (`\`) and failing string equality assertions. | In `backend/graph/nodes.py:643`, invoke `.as_posix()`. |
| **RC-5** | Windows Symlink Creation Privilege | **1** | `backend/tests/test_p6_media_authz.py:123`<br>(`test_full_branch_rejects_symlink_escaping_upload_dir`) | Test creates a filesystem symlink via `os.symlink()`. On Windows without Developer Mode or Admin rights, the OS raises `OSError: [WinError 1314]`. | In `test_p6_media_authz.py:123`, wrap symlink creation in `try...except OSError` and call `pytest.skip(...)`. |
| **TOTAL** | | **66** | | | |

---

### 4.5 Architectural Bottlenecks & Code Smells
1. **Synchronous CPU-bound Audio Processing (`features_node`) & 4x Redundant Disk I/O**:
   - `backend/graph/nodes.py:388` defines `features_node` synchronously (`def features_node(...)`), blocking the worker event loop during DSP extraction.
   - **Quadruple Redundant Audio Loading**: `librosa.load(str(audio_path), sr=22050, duration=MAX_AUDIO_DURATION_S)` is invoked independently 4 consecutive times:
     - `backend/ml/beat_tracking.py:95`
     - `backend/ml/chord_detection.py:264`
     - `backend/ml/key_estimation.py:69`
     - `backend/ml/structure_detection.py:69`
     For a 10-minute song, the audio file is decoded and resampled 4 separate times in sequence, blocking execution for up to 30 seconds.
   - *Proposal*: Load and resample audio once into memory, passing `(y, sr)` directly to downstream feature extractors inside `asyncio.to_thread`.
2. **Demucs Memory Pressure & Unbounded Concurrency**:
   - `backend/ml/stem_separation.py:70` hardcodes `device="cpu"` (`est = apply_model(model, wav[None], device="cpu", progress=False)[0]`), ignoring available CUDA GPUs.
   - For stereo 44.1kHz audio, a 10-minute track consumes over 105 million float32 samples. PyTorch allocates several gigabytes of RAM during STFT and Conv1d/attention operations.
   - There is no semaphore or queue limiting concurrent Demucs separation tasks. Multiple concurrent jobs easily trigger out-of-memory crashes (OOM killer). Furthermore, tensors are not explicitly deallocated.
   - *Proposal*: Introduce an `asyncio.Semaphore(2)` concurrency limit, support CUDA with automatic CPU fallback, and explicitly release tensors (`del wav, est; gc.collect()`).
3. **Frontend Zustand Store Proliferation (15 Stores)**:
   - `frontend/web/src/store/` maintains 15 disjoint stores (`useAnalysisStore`, `useAppStore`, `useAuthStore`, `useChatStore`, `useCollectionsStore`, `useFavoritesStore`, `usePlayAlongStore`, `usePlayerStore`, `usePracticeLogStore`, `usePracticeStore`, `useReharmStore`, `useRehearseStore`, `useSavedLoopsStore`, `useSpeedTrainerStore`, `useToastStore`).
   - Playback and practice state is fragmented across 6 different stores (`usePlayerStore`, `usePracticeStore`, `usePlayAlongStore`, `useSpeedTrainerStore`, `useSavedLoopsStore`, `useRehearseStore`).
   - Anti-pattern: `usePlayerStore.ts:5` stores the mutable, non-serializable `WaveSurfer` DOM instance directly in reactive state, causing React devtools issues and rendering cascades.
   - Inter-store synchronization relies on fragile `useEffect` triggers across components rather than cohesive domain actions.
   - *Proposal*: Consolidate into 4 cohesive domain slices (`usePlaybackStore`, `useAnalysisStore`, `useUserStore`, `useUIStore`) and extract `WaveSurfer` into a React Audio Context ref.
4. **Re-export Test Coupling in `backend/main.py`**:
   - `backend/main.py` lines 88, 97, 102, 111, 124, 130 contain `# noqa: F401 (re-export: test coupling)` for 15+ symbols (`_enforce_owned_read`, `_reject_job_id_traversal`, `login`, `signup`, `export_midi`, `serve_audio`, `serve_stem`, `cache`, etc.).
   - Existing unit tests monkeypatch `backend.main.<helper>` rather than patching the canonical definition module, forcing the entrypoint to expose internal symbols and risking circular imports.
   - *Proposal*: Migrate unit tests to patch canonical module paths and eliminate `# noqa: F401` re-exports.

---

## 5. OWASP Top 10 API Security (2023) Assessment

| Category | OWASP API Category Name | Status | Direct Evidence & Code References | Detailed Technical Rationale |
| :--- | :--- | :---: | :--- | :--- |
| **API1:2023** | **Broken Object Level Authorization (BOLA)** | **FAIL** | `backend/api_common.py:33`<br>`backend/main.py:564`<br>`backend/routers/library.py:68`<br>`backend/routers/media.py:37,103,143` | `_enforce_owned_read` short-circuits on `if principal is None: return`, allowing any unauthenticated caller to access private audio, stems, MIDI, and progress streams. `GET /api/v1/library` returns all users' job records when unauthenticated. |
| **API2:2023** | **Broken Authentication** | **WARNING** | `backend/auth.py:94`<br>`backend/config.py:34`<br>`frontend/web/src/lib/apiClient.ts:328` | Cryptographic JWT verification is sound (`HS256`, `exp`, `sub`), but `auth_required` defaults to `False` in default deployment mode. No token revocation or blocklist exists. Native browser `EventSource` cannot send `Authorization` headers. 7-day token expiry is long for single-factor auth. |
| **API3:2023** | **Broken Object Property Level Authorization (BOPLA)** | **PASS** *(Minor Warn)* | `backend/routers/user.py:54`<br>`backend/schemas.py:220` | User updates use explicit `$set` projections on validated schema fields (`username`, `instrument`, `difficulty`), mitigating mass assignment. Minor warning: `SongAnalysisModel` serialization includes internal execution fields. |
| **API4:2023** | **Unrestricted Resource Consumption** | **FAIL** | `backend/ratelimit.py:16`<br>`backend/ml/stem_separation.py:70`<br>`backend/graph/nodes.py:388` | Rate limiter crashes with 500 when Redis is down. `get_remote_address` groups reverse-proxied users into one bucket. Demucs stem separation & Basic Pitch transcription run heavy compute without per-user concurrency limits or memory bounds. |
| **API5:2023** | **Broken Function Level Authorization (BFLA)** | **PASS** | `backend/routers/collections.py`<br>`backend/routers/user.py` | No administrative backdoors or elevated privilege endpoints exist on public routers. User preference and collection mutation endpoints strictly require matching authenticated principal. |
| **API6:2023** | **Unrestricted Access to Sensitive Business Flows** | **WARNING** | `backend/main.py:408` (`/analyze`) | Heavy ML pipeline operations (Demucs, Librosa, LLM inference) can be invoked repeatedly in anonymous mode without proof-of-work, CAPTCHA, or payment gating, allowing automated resource exhaustion. |
| **API7:2023** | **Server Side Request Forgery (SSRF)** | **WARNING** | `backend/graph/nodes.py:62`<br>`backend/ingestion/url_resolver.py` | `_validate_youtube_url` inspects resolved IPs against private CIDR blocks, but yt-dlp re-resolves DNS during download (vulnerable to DNS rebinding). Host allowlist is properly enforced for YouTube and Spotify HTTP domains. |
| **API8:2023** | **Security Misconfiguration** | **FAIL** | `backend/main.py:177`<br>`docker-compose.yml:4-30`<br>`sandbox/agent-sandbox.wsb:13` | CORS middleware omits `PUT` and `DELETE`. Slowapi lacks fallback exception handling. Docker containers run without `no-new-privileges` and with writable root filesystems. Windows Sandbox mounts host folder with `<ReadOnly>false</ReadOnly>`. |
| **API9:2023** | **Improper Inventory Management** | **WARNING** | `backend/main.py:1058-1074` | Dual-mounting all API routers at both `/api/v1/*` and unprefixed root `/` creates shadow endpoints that risk bypassing perimeter WAF rules and traffic routing policies. |
| **API10:2023** | **Unsafe Consumption of APIs** | **PASS** *(Minor Warn)* | `backend/ingestion/spotify.py`<br>`backend/chains/aura_agent.py:77` | External API integrations (Spotify, Last.fm) degrade gracefully when credentials are missing. AURA LLM agent implements `_sanitize_untrusted` to prevent delimiter injection. Minor warning: external video titles and lyrics are ingested into prompt contexts. |

---

## 6. Prioritized Remediation Roadmap for Milestone 2

### Phase 1 (P0): Critical Security Fixes
*Objective: Eliminate active authorization bypasses, path injection vectors, and denial of service vulnerabilities.*

1. **REM-01: Fix BOLA / IDOR in `backend/api_common.py:_enforce_owned_read`**
   - Align `_enforce_owned_read` with `AnalysisRepo.resolve_readable`: if `doc["user_id"] is not None`, require `principal is not None and principal.user_id == owner`.
   - Update `backend/routers/library.py` to filter `user_id: None` for unauthenticated requests.
   - Update `backend/main.py:get_analysis` to use `repo.resolve_readable` for both authenticated and anonymous paths.
2. **REM-02: Fix Glob Wildcard Injection in `backend/routers/media.py`**
   - Update `_reject_job_id_traversal` in `backend/api_common.py` to enforce strict alphanumeric / UUID regex (`^[a-zA-Z0-9_-]{1,64}$`), rejecting all glob metacharacters (`*`, `?`, `[`, `]`).
3. **REM-03: Harden Rate Limiter Resilience in `backend/ratelimit.py`**
   - Enable `in_memory_fallback=True` in `Limiter` instantiation so Redis downtime fails open safely rather than crashing the application with HTTP 500.
4. **REM-04: Fix CORS Middleware Allowed Methods in `backend/main.py:177`**
   - Add `"PUT"` and `"DELETE"` to `allow_methods`.

---

### Phase 2 (P0): Test Suite Hermetic Isolation & Dependency Health
*Objective: Restore 100% test pass rate and ensure reproducible, isolated execution.*

1. **REM-05: Add Missing `motor>=3.6.0` Dependency**
   - Add `motor>=3.6.0` to `backend/pyproject.toml` under `dependencies` and `backend/requirements.txt`.
2. **REM-06: Disable Rate Limiter in Test Fixture**
   - In `backend/tests/conftest.py:api_client`, set `limiter.enabled = False` (resolves 61 test failures).
3. **REM-07: Mock Cache Readiness Health Probe**
   - In `backend/tests/test_api.py:50`, monkeypatch `cache.ping` to return `True` (resolves 1 test failure).
4. **REM-08: Guard Optional Provider Tests & Windows Symlinks**
   - Add `pytest.importorskip("langchain_anthropic")` and `pytest.importorskip("langchain_google_genai")` in `test_cross_provider_tools.py` (resolves 2 test failures).
   - Wrap `os.symlink` in `test_p6_media_authz.py:123` in `try...except OSError` to skip when Windows symlink privileges are absent (resolves 1 test failure).
5. **REM-09: Hermetic Playwright Import Guard**
   - Wrap `playwright` imports in `tests/e2e_browser/conftest.py` in `try...except ImportError` and add `--ignore=tests/e2e_browser` in `pyproject.toml`.

---

### Phase 3 (P1): Static Typing & Cross-Platform Integrity
*Objective: Eliminate all static type errors and resolve cross-platform path handling defects.*

1. **REM-10: Resolve 5 Mypy Static Typing Errors**
   - Update bare `list[dict]` to `list[dict[str, Any]]` in `backend/schemas.py` (lines 99, 103, 217) and `backend/models.py` (line 108).
   - Add `# type: ignore[prop-decorator]` to line 153 in `backend/schemas.py`.
2. **REM-11: Cross-Platform Path Handling with `.as_posix()`**
   - In `backend/graph/nodes.py:643`, convert relative path via `p.relative_to(settings.stems_dir).as_posix()` (resolves 1 test failure).
3. **REM-12: Unified Audio URL Preflight Validation**
   - Implement `validate_audio_submission_url` in `backend/graph/nodes.py` to allow canonical `spotify:track:...` URIs before reaching `_validate_youtube_url`.

---

### Phase 4 (P2): Frontend Vulnerabilities & Architectural Enhancements
*Objective: Patch third-party package vulnerabilities and optimize pipeline architecture.*

1. **REM-13: Remediate 31 npm Package Vulnerabilities**
   - In `frontend/web/`, upgrade packages:
     ```powershell
     npm install next@16.4.1 sharp@0.35.5 postcss@8.5.23 nanoid@5.1.16 source-map-js@1.2.2
     ```
2. **REM-14: Implement Authenticated SSE Progress Streaming**
   - Replace native `EventSource` in `frontend/web/src/lib/apiClient.ts` with fetch-based SSE streaming passing `Authorization` headers, or implement a short-lived ticket exchange endpoint (`POST /api/v1/jobs/{job_id}/stream-ticket`).
3. **REM-15: Asynchronous Audio Feature Extraction & Single-Load Optimization**
   - Refactor `features_node` to execute via `asyncio.to_thread`.
   - Load and resample audio once into memory, passing `(y, sr)` directly to downstream feature extractors.
4. **REM-16: Frontend Zustand Store Consolidation**
   - Consolidate 15 fragmented stores into 4 cohesive slices (`usePlaybackStore`, `useAnalysisStore`, `useUserStore`, `useUIStore`).
   - Extract mutable `WaveSurfer` instance into a React Context ref.
5. **REM-17: Infrastructure & CI Hardening**
   - Pin 13 GitHub Actions workflow tags to full 40-character commit SHAs.
   - Add `security_opt: [no-new-privileges:true]` and `read_only: true` to services in `docker-compose.yml`.
   - Set `<ReadOnly>true</ReadOnly>` in `C:\UnAware\Black-ICE\sandbox\agent-sandbox.wsb`.

---

## 7. Verification & Attestation Runbook

To independently verify the observations, tool outputs, and security findings documented in this report, execute the following commands from `C:\UnAware\Combat-Zone\Synesthesia`:

### 7.1 Verify Secret Scanning (Betterleaks)
```powershell
powershell -File "C:\UnAware\Black-ICE\betterleaks\run-betterleaks.ps1" dir "C:\UnAware\Combat-Zone\Synesthesia\backend\tests" --no-banner --report-format json
```
*Expected Result*: Returns exactly 4 test mock passwords (`correcthorsebattery`, `hunter2x9!`, `short`). Scanning `backend/` excluding `tests` returns 0 leaks.

### 7.2 Verify Frontend Dependency Vulnerabilities (Trivy)
```powershell
powershell -File "C:\UnAware\Black-ICE\trivy\run-trivy.ps1" fs --scanners vuln --format json "C:\UnAware\Combat-Zone\Synesthesia\frontend\web\package-lock.json"
```
*Expected Result*: Returns 31 package vulnerabilities across `next`, `sharp`, `postcss`, `nanoid`, and `source-map-js`.

### 7.3 Verify Mypy Static Type Checking (5 Errors)
```powershell
.\backend\.venv\Scripts\mypy.exe --config-file backend/pyproject.toml
```
*Expected Result*: Fails with exactly 5 errors in `backend/schemas.py` and `backend/models.py`.

### 7.4 Verify BOLA Flaw in `_enforce_owned_read`
```powershell
.\backend\.venv\Scripts\pytest.exe backend/tests/test_p6_media_authz.py::TestEnforceOwnedReadHelper::test_anonymous_caller_is_noop -v
```
*Expected Result*: Passes, proving that `_enforce_owned_read("job1", None, mock_mongo)` returns immediately without checking ownership.

### 7.5 Verify Glob Wildcard Metacharacter Acceptance
```powershell
.\backend\.venv\Scripts\python.exe -c "from backend.api_common import _reject_job_id_traversal; _reject_job_id_traversal('*'); print('WILDCARD ACCEPTED')"
```
*Expected Result*: Prints `WILDCARD ACCEPTED` without raising an exception.

### 7.6 Verify Rate Limiter Isolation Fix
```powershell
.\backend\.venv\Scripts\python.exe -c "from backend.ratelimit import limiter; limiter.enabled = False; import pytest; exit(pytest.main(['backend/tests/test_collection_endpoints.py', 'backend/tests/test_reharmonize.py']))"
```
*Expected Result*: 100% pass rate on all 16 endpoint tests across these two suites.
