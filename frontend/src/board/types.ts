// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Universität Osnabrück (virtUOS)

/** JSON of `GET /api/displays/board/` (desksharing.board_view). */

export type BoardTheme = "light" | "dark" | "auto";

export interface BoardPerson {
  name: string;
  /** "A"–"Z" or "#". */
  letter: string;
  place: string;
  /** Start of a later booking today; null when already there. */
  from: string | null;
  status: string | null;
  status_until: string | null;
}

export interface BoardSlot {
  start: string;
  end: string;
  text: string;
}

export interface BoardRoom {
  id: number;
  name: string;
  capacity: number | null;
  slots: BoardSlot[];
}

export interface BoardData {
  state: "board";
  theme: BoardTheme;
  name: string;
  pools: string[];
  /** Local day, YYYY-MM-DD. */
  date: string;
  now: string;
  /** [first hour, end hour) of the timeline. */
  hours: [number, number];
  people: BoardPerson[];
  rooms: BoardRoom[];
}

export interface BoardPairing {
  state: "pairing";
  code: string;
  expires_at: string;
}

export type BoardState = BoardData | BoardPairing;
