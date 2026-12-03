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
  content: "staff";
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

export type ItemState = "free" | "reserved" | "late" | "in_use" | "closed" | "out_of_service";

export interface BoardItemSlot {
  start: string;
  end: string;
  /** Booking code, never a person. */
  code: string;
  /** Ended today (shown dimmed). */
  past: boolean;
}

export interface BoardItem {
  id: number;
  title: string;
  inventory_number: string;
  state: ItemState;
  late_minutes: number | null;
  /** Start of the next booking today while free. */
  free_until: string | null;
  /** Next opening while closed. */
  next_open: string | null;
  slots: BoardItemSlot[];
}

/** JSON of an item board (desksharing.item_board_view): self-service units
 *  of lending pools, ordered by title, then inventory number. */
export interface ItemBoardData {
  state: "board";
  content: "items";
  theme: BoardTheme;
  name: string;
  pools: string[];
  date: string;
  now: string;
  hours: [number, number];
  items: BoardItem[];
}

export type BoardState = BoardData | ItemBoardData | BoardPairing;
