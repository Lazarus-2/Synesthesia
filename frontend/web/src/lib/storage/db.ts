import Dexie, { type Table } from 'dexie';
import type { SongAnalysis, ChordEvent, BeatEvent, SongSection, RomanAnalysis } from '../../types';

export interface OfflineSongMetadata {
  id: string; // job_id or song id
  title: string;
  artist: string;
  key: string;
  tempo: number;
  lastPlayedAt: number; // Unix timestamp in ms
  pinned: boolean | number; // 0 or 1, or boolean
  totalSizeBytes: number; // Estimated/actual bytes on disk
  duration?: number;
  stems?: string[]; // e.g. ['vocals', 'drums', 'bass', 'other', 'full']
  chords?: ChordEvent[];
  beats?: BeatEvent[];
  sections?: SongSection[];
  roman?: RomanAnalysis;
  fullAnalysis?: SongAnalysis;
  updatedAt?: number;
}

export interface OfflinePracticeLog {
  id?: string;
  songId: string;
  timestamp: number;
  tempoPercent: number;
  loopCount: number;
  synced: boolean | number; // 0 (false) or 1 (true)
}

export class SynesthesiaOfflineDB extends Dexie {
  songs!: Table<OfflineSongMetadata, string>;
  practiceLogs!: Table<OfflinePracticeLog, string>;

  constructor() {
    super('SynesthesiaOfflineDB');

    // Define tables and indexed fields
    this.version(1).stores({
      songs: 'id, title, artist, key, tempo, lastPlayedAt, pinned, totalSizeBytes',
      practiceLogs: 'id, songId, timestamp, tempoPercent, loopCount, synced',
    });
  }
}

export const offlineDb = new SynesthesiaOfflineDB();
