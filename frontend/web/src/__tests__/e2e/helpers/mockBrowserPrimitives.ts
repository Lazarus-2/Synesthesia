import { vi } from "vitest";

export interface MockHarnessOptions {
  webGpuSupported?: boolean;
  webGl2Supported?: boolean;
  crossOriginIsolated?: boolean;
  opfsQuotaErrorAfterBytes?: number;
  webTransportTimeout?: boolean;
}

export interface MockAudioParamInstance {
  value: number;
  setValueAtTime: (val: number, time: number) => void;
  linearRampToValueAtTime: (val: number, time: number) => void;
  exponentialRampToValueAtTime: (val: number, time: number) => void;
  setTargetAtTime: (target: number, startTime: number, timeConstant: number) => void;
  cancelScheduledValues: (startTime: number) => void;
}

export interface MockAudioNodeInstance {
  connect: (dest: any) => any;
  disconnect: () => void;
  numberOfInputs: number;
  numberOfOutputs: number;
}

export function setupBrowserMocks(options: MockHarnessOptions = {}) {
  const {
    webGpuSupported = true,
    webGl2Supported = true,
    crossOriginIsolated = true,
    opfsQuotaErrorAfterBytes = Infinity,
    webTransportTimeout = false,
  } = options;

  // 1. window.crossOriginIsolated & SharedArrayBuffer
  Object.defineProperty(window, "crossOriginIsolated", {
    value: crossOriginIsolated,
    configurable: true,
    writable: true,
  });

  if (crossOriginIsolated && typeof window.SharedArrayBuffer === "undefined") {
    (window as any).SharedArrayBuffer = ArrayBuffer;
  }

  // Polyfill scrollTo for jsdom
  if (!Element.prototype.scrollTo) {
    Element.prototype.scrollTo = vi.fn();
  }

  // 2. WebAudio Node Graph Mocks
  class MockAudioParam implements MockAudioParamInstance {
    value = 1.0;
    setValueAtTime = vi.fn().mockImplementation((val: number) => {
      this.value = val;
    });
    linearRampToValueAtTime = vi.fn().mockImplementation((val: number) => {
      this.value = val;
    });
    exponentialRampToValueAtTime = vi.fn().mockImplementation((val: number) => {
      this.value = val;
    });
    setTargetAtTime = vi.fn().mockImplementation((target: number) => {
      this.value = target;
    });
    cancelScheduledValues = vi.fn();
  }

  class MockAudioNode implements MockAudioNodeInstance {
    connect = vi.fn().mockReturnValue(this);
    disconnect = vi.fn();
    numberOfInputs = 1;
    numberOfOutputs = 1;
    _channelCount = 2;
    _channelCountMode = "max";
    _channelInterpretation = "speakers";
    _maxChannelCount = 2;
    addEventListener = vi.fn();
    removeEventListener = vi.fn();
    dispatchEvent = vi.fn();

    get channelCount() {
      return this._channelCount;
    }
    set channelCount(val: number) {
      this._channelCount = val;
    }

    get channelCountMode() {
      return this._channelCountMode;
    }
    set channelCountMode(val: string) {
      this._channelCountMode = val;
    }

    get channelInterpretation() {
      return this._channelInterpretation;
    }
    set channelInterpretation(val: string) {
      this._channelInterpretation = val;
    }

    get maxChannelCount() {
      return this._maxChannelCount;
    }
    set maxChannelCount(val: number) {
      this._maxChannelCount = val;
    }
  }

  class MockAudioDestinationNode extends MockAudioNode {
    override _maxChannelCount = 2;
  }

  class MockGainNode extends MockAudioNode {
    gain = new MockAudioParam();
  }

  class MockAnalyserNode extends MockAudioNode {
    fftSize = 2048;
    frequencyBinCount = 1024;
    minDecibels = -100;
    maxDecibels = -30;
    smoothingTimeConstant = 0.8;

    getByteFrequencyData = vi.fn().mockImplementation((arr: Uint8Array) => {
      for (let i = 0; i < arr.length; i++) {
        // Deterministic spectral energy distribution based on harmonic bins
        arr[i] = Math.floor(Math.sin(i / 10) * 100 + 128);
      }
    });

    getFloatFrequencyData = vi.fn().mockImplementation((arr: Float32Array) => {
      for (let i = 0; i < arr.length; i++) {
        arr[i] = -50 + Math.sin(i / 10) * 30;
      }
    });

    getByteTimeDomainData = vi.fn().mockImplementation((arr: Uint8Array) => {
      for (let i = 0; i < arr.length; i++) {
        arr[i] = 128 + Math.floor(Math.sin(i / 5) * 60);
      }
    });
  }

  class MockAudioBufferSourceNode extends MockAudioNode {
    buffer: any = null;
    playbackRate = new MockAudioParam();
    loop = false;
    loopStart = 0;
    loopEnd = 0;
    start = vi.fn();
    stop = vi.fn();
    onended: (() => void) | null = null;
  }

  class MockConstantSourceNode extends MockAudioNode {
    offset = new MockAudioParam();
    start = vi.fn();
    stop = vi.fn();
    onended: (() => void) | null = null;
  }

  class MockAudioWorkletNode extends MockAudioNode {
    parameters = new Map<string, MockAudioParam>([
      ["pitchSemitones", new MockAudioParam()],
      ["playbackRate", new MockAudioParam()],
    ]);
    port = {
      postMessage: vi.fn(),
      onmessage: null as ((ev: MessageEvent) => void) | null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    };
  }

  class MockAudioListener {
    forwardX = new MockAudioParam();
    forwardY = new MockAudioParam();
    forwardZ = new MockAudioParam();
    upX = new MockAudioParam();
    upY = new MockAudioParam();
    upZ = new MockAudioParam();
    positionX = new MockAudioParam();
    positionY = new MockAudioParam();
    positionZ = new MockAudioParam();
  }

  class MockAudioContext {
    state = "running";
    sampleRate = 44100;
    currentTime = 0;
    destination = new MockAudioDestinationNode();
    listener = new MockAudioListener();
    addEventListener = vi.fn();
    removeEventListener = vi.fn();
    dispatchEvent = vi.fn();
    createGain = vi.fn().mockImplementation(() => new MockGainNode());
    createAnalyser = vi.fn().mockImplementation(() => new MockAnalyserNode());
    createMediaElementSource = vi.fn().mockImplementation(() => new MockAudioNode());
    createBufferSource = vi.fn().mockImplementation(() => new MockAudioBufferSourceNode());
    createConstantSource = vi.fn().mockImplementation(() => new MockConstantSourceNode());
    createBuffer = vi.fn().mockImplementation((channels: number, length: number, sampleRate: number) => ({
      numberOfChannels: channels,
      length,
      sampleRate,
      duration: length / sampleRate,
      getChannelData: vi.fn().mockReturnValue(new Float32Array(length)),
    }));
    decodeAudioData = vi.fn().mockImplementation(async (buffer: ArrayBuffer, successCallback?: any, errorCallback?: any) => {
      if (!buffer || buffer.byteLength === 0) {
        const err = new DOMException("Unable to decode audio data", "EncodingError");
        if (typeof errorCallback === "function") {
          errorCallback(err);
        }
        throw err;
      }
      const audioBuffer = {
        numberOfChannels: 2,
        length: 44100 * 5,
        sampleRate: 44100,
        duration: 5.0,
        getChannelData: vi.fn().mockReturnValue(new Float32Array(44100 * 5)),
      };
      if (typeof successCallback === "function") {
        successCallback(audioBuffer);
      }
      return audioBuffer;
    });
    resume = vi.fn().mockImplementation(async () => {
      this.state = "running";
    });
    suspend = vi.fn().mockImplementation(async () => {
      this.state = "suspended";
    });
    close = vi.fn().mockImplementation(async () => {
      this.state = "closed";
    });
    audioWorklet = {
      addModule: vi.fn().mockResolvedValue(undefined),
    };
  }

  vi.stubGlobal("AudioParam", MockAudioParam);
  vi.stubGlobal("AudioNode", MockAudioNode);
  vi.stubGlobal("AudioDestinationNode", MockAudioDestinationNode);
  vi.stubGlobal("AudioListener", MockAudioListener);
  vi.stubGlobal("ConstantSourceNode", MockConstantSourceNode);
  vi.stubGlobal("GainNode", MockGainNode);
  vi.stubGlobal("AnalyserNode", MockAnalyserNode);
  vi.stubGlobal("AudioContext", MockAudioContext);
  vi.stubGlobal("webkitAudioContext", MockAudioContext);
  vi.stubGlobal("AudioWorkletNode", MockAudioWorkletNode);

  // 3. WebGPU Mock
  if (webGpuSupported) {
    const mockDevice = {
      lost: new Promise(() => {}),
      createShaderModule: vi.fn().mockReturnValue({}),
      createRenderPipeline: vi.fn().mockReturnValue({}),
      createBuffer: vi.fn().mockImplementation(({ size }: { size: number }) => ({
        size,
        destroy: vi.fn(),
      })),
      createBindGroup: vi.fn().mockReturnValue({}),
      queue: {
        writeBuffer: vi.fn(),
        submit: vi.fn(),
      },
      destroy: vi.fn(),
    };

    const mockAdapter = {
      requestDevice: vi.fn().mockResolvedValue(mockDevice),
    };

    const mockGpu = {
      requestAdapter: vi.fn().mockResolvedValue(mockAdapter),
    };

    vi.stubGlobal("navigator", {
      ...navigator,
      gpu: mockGpu,
    });
  } else {
    vi.stubGlobal("navigator", {
      ...navigator,
      gpu: undefined,
    });
  }

  // 4. WebGL 2 Mock on Canvas
  const originalGetContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = vi.fn().mockImplementation(function (
    this: HTMLCanvasElement,
    contextId: string,
    ...args: any[]
  ) {
    if (contextId === "webgl2") {
      if (!webGl2Supported) return null;
      return {
        createShader: vi.fn().mockReturnValue({}),
        shaderSource: vi.fn(),
        compileShader: vi.fn(),
        getShaderParameter: vi.fn().mockReturnValue(true),
        createProgram: vi.fn().mockReturnValue({}),
        attachShader: vi.fn(),
        linkProgram: vi.fn(),
        getProgramParameter: vi.fn().mockReturnValue(true),
        useProgram: vi.fn(),
        createBuffer: vi.fn().mockReturnValue({}),
        bindBuffer: vi.fn(),
        bufferData: vi.fn(),
        drawArrays: vi.fn(),
        getUniformLocation: vi.fn().mockReturnValue({}),
        uniform1f: vi.fn(),
        uniform2fv: vi.fn(),
        uniform1fv: vi.fn(),
        viewport: vi.fn(),
        clearColor: vi.fn(),
        clear: vi.fn(),
        getExtension: vi.fn().mockReturnValue(null),
      };
    }
    if (contextId === "webgpu") {
      if (!webGpuSupported) return null;
      return {
        configure: vi.fn(),
        getCurrentTexture: vi.fn().mockReturnValue({
          createView: vi.fn(),
        }),
      };
    }
    return originalGetContext.apply(this, [contextId as any, ...args]);
  });

  // 5. OPFS Mock
  let writtenBytes = 0;
  const mockVirtualFiles = new Map<string, Uint8Array>();

  const createMockFileHandle = (fileName: string) => ({
    name: fileName,
    kind: "file" as const,
    createWritable: vi.fn().mockImplementation(async () => ({
      write: vi.fn().mockImplementation(async (data: ArrayBuffer | Uint8Array | Blob | any) => {
        let len = (data as any)?.byteLength ?? (data as any)?.size ?? 0;
        let bytes: Uint8Array;
        if (typeof Blob !== "undefined" && data instanceof Blob) {
          len = data.size;
          if (typeof data.arrayBuffer === "function") {
            const buf = await data.arrayBuffer();
            bytes = new Uint8Array(buf);
          } else {
            bytes = new Uint8Array(data.size);
          }
        } else if (data && typeof data.byteLength === "number") {
          len = data.byteLength;
          if (data instanceof Uint8Array) {
            bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
          } else if (data instanceof ArrayBuffer) {
            bytes = new Uint8Array(data);
          } else if (ArrayBuffer.isView(data)) {
            bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
          } else {
            bytes = new Uint8Array(data);
          }
        } else if (data && typeof (data as any).size === "number") {
          len = (data as any).size;
          bytes = new Uint8Array(len);
        } else {
          len = 0;
          bytes = new Uint8Array();
        }

        const existing = mockVirtualFiles.get(fileName);
        const prevLen = existing ? existing.byteLength : 0;
        if (writtenBytes - prevLen + len > opfsQuotaErrorAfterBytes) {
          const err = new DOMException("The quota has been exceeded.", "QuotaExceededError");
          throw err;
        }
        writtenBytes = Math.max(0, writtenBytes - prevLen + len);
        mockVirtualFiles.set(fileName, bytes);
      }),
      seek: vi.fn().mockResolvedValue(undefined),
      truncate: vi.fn().mockResolvedValue(undefined),
      close: vi.fn().mockResolvedValue(undefined),
    })),
    getFile: vi.fn().mockImplementation(async () => {
      const data = mockVirtualFiles.get(fileName) || new Uint8Array();
      return new File([data], fileName, { type: "audio/ogg; codecs=opus" });
    }),
  });

  const mockDirHandle: any = {
    kind: "directory" as const,
    name: "root",
    getFileHandle: vi.fn().mockImplementation(async (name: string, opts?: { create?: boolean }) => {
      if (!opts?.create && !mockVirtualFiles.has(name)) {
        throw new DOMException("A requested file or directory could not be found.", "NotFoundError");
      }
      return createMockFileHandle(name);
    }),
    getDirectoryHandle: vi.fn().mockImplementation(async (_name: string) => mockDirHandle),
    removeEntry: vi.fn().mockImplementation(async (name: string) => {
      const existing = mockVirtualFiles.get(name);
      if (!existing) {
        throw new DOMException("A requested file or directory could not be found.", "NotFoundError");
      }
      writtenBytes = Math.max(0, writtenBytes - existing.byteLength);
      mockVirtualFiles.delete(name);
    }),
    values: vi.fn().mockImplementation(async function* () {
      for (const name of mockVirtualFiles.keys()) {
        yield createMockFileHandle(name);
      }
    }),
  };

  const mockStorage = {
    getDirectory: vi.fn().mockResolvedValue(mockDirHandle),
    persist: vi.fn().mockResolvedValue(true),
    estimate: vi.fn().mockImplementation(async () => ({
      quota: 10 * 1024 * 1024 * 1024, // 10 GB
      usage: writtenBytes,
    })),
  };

  vi.stubGlobal("navigator", {
    ...navigator,
    storage: mockStorage,
    gpu: webGpuSupported ? (navigator as any).gpu : undefined,
  });

  // 6. WebTransport Mock
  class MockWebTransport {
    url: string;
    ready: Promise<void>;
    closed: Promise<{ closeCode?: number; reason?: string }>;
    datagramWrite = vi.fn().mockResolvedValue(undefined);
    datagrams: {
      readable: ReadableStream;
      writable: WritableStream;
      maxDatagramSize: number;
    };

    constructor(url: string) {
      this.url = url;
      if (webTransportTimeout) {
        this.ready = new Promise((_, reject) =>
          setTimeout(() => reject(new Error("Connection timed out after 1.5s")), 100)
        );
      } else {
        this.ready = Promise.resolve();
      }
      this.closed = new Promise(() => {});
      this.datagrams = {
        readable: new ReadableStream({
          start(_controller) {},
        }),
        writable: new WritableStream({
          write: (chunk) => this.datagramWrite(chunk),
        }),
        maxDatagramSize: 1200,
      };
    }

    createBidirectionalStream = vi.fn().mockResolvedValue({
      readable: new ReadableStream(),
      writable: new WritableStream(),
    });

    close = vi.fn().mockImplementation(() => {
      this.closed = Promise.resolve({ closeCode: 0, reason: "Normal closure" });
    });
  }

  vi.stubGlobal("WebTransport", MockWebTransport);

  return {
    mockVirtualFiles,
    getWrittenBytes: () => writtenBytes,
    resetWrittenBytes: () => {
      writtenBytes = 0;
    },
    restore: () => {
      HTMLCanvasElement.prototype.getContext = originalGetContext;
      vi.unstubAllGlobals();
    },
  };
}

// ============================================================================
// Authoritative Mathematical & Theoretical Domain Helper Functions
// ============================================================================

export function getGuitarPitch(stringIdx: number, fret: number, tuning: number[]): number {
  return tuning[stringIdx] + fret;
}

export function computeSmoothnessScore(voicesA: number[], voicesB: number[]): {
  score: number;
  displacements: number[];
  commonTones: number[];
} {
  const n = Math.max(voicesA.length, voicesB.length);
  // Common tones are pitches present in both chords
  const commonTones = voicesA.filter((v) => voicesB.includes(v));

  // Voice leading minimal displacement mapping
  const aSorted = [...voicesA].sort((x, y) => x - y);
  const bSorted = [...voicesB].sort((x, y) => x - y);

  // If cardinalities differ, pad with root doubling
  while (aSorted.length < n) aSorted.push(aSorted[0]);
  while (bSorted.length < n) bSorted.push(bSorted[0]);

  const displacements: number[] = [];
  let sumDisp = 0;

  for (let i = 0; i < n; i++) {
    const d = bSorted[i] - aSorted[i];
    displacements.push(d);
    sumDisp += Math.abs(d);
  }

  const rawScore = 100 * (1 - sumDisp / (12 * n));
  const score = Math.max(0, Math.round(rawScore * 10) / 10);
  return { score, displacements, commonTones };
}

export function calculateNtpOffset(t0: number, t1: number, t2: number, t3: number) {
  const rtt = t3 - t0 - (t2 - t1);
  const offset = (t1 - t0 + (t2 - t3)) / 2;
  return { rtt, offset };
}

export function clampMicroSlewRate(driftMs: number): number {
  const adjustment = driftMs * 0.00005;
  const clamped = Math.max(-0.005, Math.min(0.005, adjustment));
  return 1.0 + clamped;
}

export function calculatePitchShiftCents(rate: number): number {
  return Math.abs(1200 * Math.log2(rate));
}

export function calculateSyllableHold(syllableCount: number): number {
  const raw = syllableCount * 0.25;
  return Math.min(1.8, Math.max(0.5, raw));
}
