/**
 * Blocks of arms in the flat cell list (the server's `doc/arms.py` has the rules).
 *
 * A block is a header cell followed by the cells of its arms, arm after arm. The notebook shows it as
 * one block with a tab per arm, so only the cells of the arm whose tab is open are on the page.
 * Positions (`@3`, "cell 3") count a block as one cell; inside a tab they go on as if that arm were kept.
 */

import { createContext } from "react";
import type { ArmInfo, ArmRef, ArmsBlock, Cell } from "../protocol/types";
import { flagsOf, withArm } from "../sync/ops";

/** The arm whose cells are being rendered: a cell added there belongs to it. */
export const ArmScope = createContext<ArmRef | null>(null);

/** Which arm's tab is open in each block, by block id. A block that is not listed shows its first arm. */
export type Tabs = Readonly<Record<string, string>>;

export function armOf(cell: Cell | undefined): ArmRef | null {
  return cell === undefined ? null : (flagsOf(cell).arm ?? null);
}

export function blockOf(cell: Cell | undefined): ArmsBlock | null {
  return cell === undefined ? null : (flagsOf(cell).arms ?? null);
}

export function armKey(arm: ArmRef): string {
  return `${arm.group}/${arm.id}`;
}

export function armName(arm: ArmInfo): string {
  return `${arm.id.toUpperCase()} · ${arm.title}`;
}

export interface BlockRow {
  header: Cell;
  block: ArmsBlock;
  /** The index of the header in the flat list. */
  index: number;
  /** The index right after the block's last cell. */
  end: number;
  /** The cells of each arm, by arm id. */
  cells: Readonly<Record<string, Cell[]>>;
}

/** The notebook as it is laid out: a plain cell with its flat index, or a whole block. */
export type Row = { cell: Cell; index: number } | BlockRow;

export function isBlock(row: Row): row is BlockRow {
  return "block" in row;
}

export function rows(cells: readonly Cell[]): Row[] {
  const result: Row[] = [];
  for (let index = 0; index < cells.length; index++) {
    const cell = cells[index]!;
    const block = blockOf(cell);
    if (block === null) {
      result.push({ cell, index });
      continue;
    }
    const members: Record<string, Cell[]> = Object.fromEntries(block.arms.map((arm) => [arm.id, []]));
    let end = index + 1;
    for (let arm = armOf(cells[end]); arm !== null && arm.group === block.id; arm = armOf(cells[end])) {
      members[arm.id]?.push(cells[end]!);
      end++;
    }
    result.push({ header: cell, block, index, end, cells: members });
    index = end - 1;
  }
  return result;
}

/** The block that a cell is the header of, or a member of. */
export function blockAt(cells: readonly Cell[], cell: Cell | undefined): BlockRow | null {
  const group = blockOf(cell)?.id ?? armOf(cell)?.group;
  if (group === undefined) return null;
  return rows(cells).find((row): row is BlockRow => isBlock(row) && row.block.id === group) ?? null;
}

export function sameArm(one: ArmRef | null, other: ArmRef | null): boolean {
  return one !== null && other !== null && one.group === other.group && one.id === other.id;
}

/** Where a new cell goes in the flat list, and the arm it then belongs to (null: none). */
export interface Place {
  index: number;
  arm: ArmRef | null;
}

/**
 * Where a cell that was taken out goes back: `index` is where it was. A cell of an arm goes back among
 * that arm's cells; when the arm is gone it is a plain cell. No other cell ever lands inside a block.
 */
export function home(cells: readonly Cell[], cell: Cell, index: number): { cell: Cell; index: number } {
  const arm = armOf(cell);
  const block = blockAt(cells, cell);
  const own = arm === null ? undefined : block?.cells[arm.id];
  if (arm !== null && block !== null && own !== undefined) {
    const start = armStart(block, arm.id);
    return { cell, index: Math.min(Math.max(index, start), start + own.length) };
  }
  let place = Math.min(index, cells.length);
  while (armOf(cells[place]) !== null) place++;
  return { cell: withArm(cell, null), index: place };
}

/** The arm whose tab is open in a block. */
export function openArm(block: ArmsBlock, tabs: Tabs): string {
  const chosen = tabs[block.id];
  return block.arms.some((arm) => arm.id === chosen) ? chosen! : block.arms[0]!.id;
}

/** The index in the flat list where the first cell of an arm is, or goes. */
export function armStart(row: BlockRow, arm: string): number {
  let start = row.index + 1;
  for (const other of row.block.arms) {
    if (other.id === arm) break;
    start += row.cells[other.id]?.length ?? 0;
  }
  return start;
}

/** The cells on the page, top to bottom: a block is its header, then the cells of its open arm. */
export function visibleCells(cells: readonly Cell[], tabs: Tabs): Cell[] {
  return rows(cells).flatMap((row) =>
    isBlock(row) ? [row.header, ...(row.cells[openArm(row.block, tabs)] ?? [])] : [row.cell],
  );
}

/** The cells outside the arms: what `@3` counts, and what "run all" runs. */
export function mainCells(cells: readonly Cell[]): Cell[] {
  return cells.filter((cell) => armOf(cell) === null);
}

/** The 1-based position of every cell: a block counts as one, an arm's cells go on from the cell above the block. */
export function positions(cells: readonly Cell[]): Map<string, number> {
  const result = new Map<string, number>();
  let position = 0;
  for (const row of rows(cells)) {
    if (!isBlock(row)) {
      result.set(row.cell.id, ++position);
      continue;
    }
    for (const members of Object.values(row.cells)) {
      members.forEach((cell, offset) => result.set(cell.id, position + offset + 1));
    }
    result.set(row.header.id, ++position);
  }
  return result;
}
