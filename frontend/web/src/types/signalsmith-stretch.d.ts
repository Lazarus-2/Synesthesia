declare module "signalsmith-stretch" {
  export interface SignalsmithScheduleOptions {
    /** AudioContext time (seconds) for this scheduled change */
    output?: number;
    /** Whether audio processing is active */
    active?: boolean;
    /** Position in input buffer (seconds, buffer mode only) */
    input?: number;
    /** Playback rate (e.g. 0.5 = half speed, buffer mode only) */
    rate?: number;
    /** Pitch shift in semitones */
    semitones?: number;
    /** Tonality limit in Hz (default 8000) */
    tonalityHz?: number;
    /** Formant pitch shift in semitones */
    formantSemitones?: number;
    /** Enable automatic formant compensation */
    formantCompensation?: boolean;
    /** Approximate fundamental frequency in Hz for formant analysis (0 = pitch-tracking) */
    formantBaseHz?: number;
    /** Loop start position in input buffer (seconds, buffer mode only) */
    loopStart?: number;
    /** Loop end position in input buffer (seconds, buffer mode only) */
    loopEnd?: number;
  }

  export interface SignalsmithConfigureOptions {
    /** Processing block length in ms (e.g. 120) or 0/null to use preset */
    blockMs?: number | null;
    /** Analysis interval in ms (default blockMs / 4) */
    intervalMs?: number;
    /** Spread computation across audio quanta */
    splitComputation?: boolean;
    /** Built-in quality/CPU preset when blockMs is 0 or null */
    preset?: "default" | "cheaper";
  }

  export interface SignalsmithBufferExtent {
    start: number;
    end: number;
  }

  export interface SignalsmithStretchNode extends AudioWorkletNode {
    /** Current playback position in seconds within added buffers */
    inputTime: number;
    /** Schedule parameter/transport updates */
    schedule(options: SignalsmithScheduleOptions): Promise<void>;
    /** Start playback/processing immediately or at scheduled AudioContext time */
    start(when?: number, offset?: number, duration?: number): Promise<void>;
    /** Stop playback/processing immediately or at scheduled AudioContext time */
    stop(when?: number): Promise<void>;
    /** Append channel buffers (one Float32Array per channel) */
    addBuffers(buffers: Float32Array[], transfer?: Transferable[]): Promise<number>;
    /** Drop all buffers or buffers prior to `toSeconds` */
    dropBuffers(): Promise<void>;
    dropBuffers(toSeconds: number): Promise<SignalsmithBufferExtent>;
    /** Query processing latency in seconds */
    latency(): Promise<number>;
    /** Configure block/interval/preset parameters */
    configure(options: SignalsmithConfigureOptions): Promise<void>;
    /** Set periodic inputTime update interval and callback */
    setUpdateInterval(
      seconds: number,
      callback?: (inputTime: number) => void
    ): Promise<void>;
  }

  export interface SignalsmithStretchFactory {
    (
      audioContext: BaseAudioContext,
      channelOptions?: AudioWorkletNodeOptions
    ): Promise<SignalsmithStretchNode>;
    moduleUrl?: string;
  }

  const SignalsmithStretch: SignalsmithStretchFactory;
  export default SignalsmithStretch;
}
