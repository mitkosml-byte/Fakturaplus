// The week's schedule as a picture to send the team: the names and the
// shifts' times - never hours or pay - for everyone who has a shift or leave
// that week, not only those that fit on the screen. Drawn on a canvas in the
// browser and shared as a PNG through the phone's share sheet (Viber,
// WhatsApp...), or saved where there is none (a computer's browser).
// The app ships to the browser; a native build has no canvas, so the
// schedule shows the button on the web only.
import { COLORS, withAlpha } from '../theme/colors';

export type PictureCell =
  // "16:00" and "19:00" - or, for more than one shift a day, "8–12", "14–19", "+1".
  | { kind: 'shift'; lines: string[] }
  | { kind: 'leave'; label: string; color: string }
  | null;

export interface PictureRow {
  name: string;
  color: string;
  cells: PictureCell[]; // Monday to Sunday
}

export interface PictureDay {
  name: string; // "Пн"
  date: string; // "21.12"
  holiday: boolean;
}

export interface SchedulePicture {
  title: string; // "Работен график"
  period: string; // "21 – 27 декември 2026"
  days: PictureDay[];
  rows: PictureRow[];
}

// In points, drawn 3 times over for a sharp picture on a phone.
const WIDTH = 420;
const SCALE = 3;
// Most phones will not make a canvas bigger than this (a very big team is
// drawn a little less sharp instead).
const MAX_PIXELS = 16_000_000;
const PAD = 18;
const GAP = 5;
const HEADER = 92;
const DAYS = 46;
const NAME = 26;
const CELL = 54;
const AFTER_ROW = 14;
const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
const WHITE = '#FFFFFF';

type Ctx = CanvasRenderingContext2D;

function box(ctx: Ctx, x: number, y: number, w: number, h: number, r: number): void {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

// The biggest size up to `size` at which the widest line fits.
function fitFont(ctx: Ctx, lines: string[], weight: number, size: number, maxWidth: number, smallest: number): number {
  for (let s = size; s > smallest; s -= 0.5) {
    ctx.font = `${weight} ${s}px ${FONT}`;
    if (lines.every((line) => ctx.measureText(line).width <= maxWidth)) return s;
  }
  ctx.font = `${weight} ${smallest}px ${FONT}`;
  return smallest;
}

function ellipsize(ctx: Ctx, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let cut = text;
  while (cut.length > 1 && ctx.measureText(`${cut}…`).width > maxWidth) cut = cut.slice(0, -1);
  return `${cut.trimEnd()}…`;
}

export function drawSchedulePicture(picture: SchedulePicture): HTMLCanvasElement {
  const cellWidth = (WIDTH - PAD * 2 - GAP * 6) / 7;
  const rowHeight = NAME + CELL + AFTER_ROW;
  const height = HEADER + DAYS + picture.rows.length * rowHeight + PAD;
  const scale = Math.min(SCALE, Math.sqrt(MAX_PIXELS / (WIDTH * height)));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(WIDTH * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('No canvas here');
  ctx.scale(scale, scale);

  // The app's own colours: its background, with the accent's glow on top.
  ctx.fillStyle = COLORS.background;
  ctx.fillRect(0, 0, WIDTH, height);
  const glow = ctx.createLinearGradient(0, 0, 0, 190);
  glow.addColorStop(0, withAlpha(COLORS.primary, 0.4));
  glow.addColorStop(1, withAlpha(COLORS.primary, 0));
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, WIDTH, 190);

  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';
  ctx.fillStyle = WHITE;
  ctx.font = `800 23px ${FONT}`;
  ctx.fillText(ellipsize(ctx, picture.title, WIDTH - PAD * 2), PAD, 44);
  ctx.fillStyle = COLORS.textSecondary;
  ctx.font = `500 14px ${FONT}`;
  ctx.fillText(ellipsize(ctx, picture.period, WIDTH - PAD * 2), PAD, 68);

  // The days: name, date, a star on a public holiday.
  ctx.textAlign = 'center';
  picture.days.forEach((day, i) => {
    const middle = PAD + i * (cellWidth + GAP) + cellWidth / 2;
    ctx.fillStyle = day.holiday ? COLORS.warning : COLORS.textSecondary;
    ctx.font = `700 12.5px ${FONT}`;
    ctx.fillText(day.name, middle, HEADER + 14);
    ctx.fillStyle = day.holiday ? withAlpha(COLORS.warning, 0.8) : COLORS.textMuted;
    ctx.font = `500 11px ${FONT}`;
    ctx.fillText(day.date, middle, HEADER + 29);
    if (day.holiday) {
      ctx.fillStyle = COLORS.warning;
      ctx.font = `9px ${FONT}`;
      ctx.fillText('★', middle, HEADER + 41);
    }
  });

  // Each person: their colour and name, then the week.
  let y = HEADER + DAYS;
  picture.rows.forEach((row) => {
    ctx.textAlign = 'left';
    ctx.fillStyle = row.color;
    ctx.beginPath();
    ctx.arc(PAD + 4, y + 10, 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = WHITE;
    ctx.font = `700 15px ${FONT}`;
    ctx.fillText(ellipsize(ctx, row.name, WIDTH - PAD * 2 - 14), PAD + 14, y + 15);

    const top = y + NAME;
    ctx.textAlign = 'center';
    row.cells.forEach((cell, i) => {
      const x = PAD + i * (cellWidth + GAP);
      const middle = x + cellWidth / 2;
      box(ctx, x + 0.75, top + 0.75, cellWidth - 1.5, CELL - 1.5, 9);
      if (!cell) {
        ctx.fillStyle = withAlpha(WHITE, 0.04);
        ctx.fill();
        ctx.strokeStyle = withAlpha(WHITE, 0.08);
        ctx.lineWidth = 1;
        ctx.stroke();
        return;
      }
      const color = cell.kind === 'shift' ? row.color : cell.color;
      ctx.fillStyle = withAlpha(color, cell.kind === 'shift' ? 0.22 : 0.15);
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.stroke();
      const lines = cell.kind === 'shift' ? cell.lines : [cell.label];
      const size = cell.kind === 'shift' && lines.length === 2 && !lines[0].includes('–')
        ? fitFont(ctx, lines, 700, 14, cellWidth - 6, 9)
        : fitFont(ctx, lines, 700, 11.5, cellWidth - 6, 8);
      const lineHeight = size * 1.25;
      const first = top + (CELL - lineHeight * lines.length) / 2 + size;
      ctx.fillStyle = cell.kind === 'shift' ? WHITE : color;
      lines.forEach((line, n) => ctx.fillText(line, middle, first + n * lineHeight));
    });
    y += rowHeight;
  });
  return canvas;
}

// The picture as a PNG file, made at once - the share sheet opens only
// right after the tap, and waiting for the picture could lose that.
function pngFile(canvas: HTMLCanvasElement, fileName: string): File {
  const data = canvas.toDataURL('image/png');
  const bytes = atob(data.slice(data.indexOf(',') + 1));
  const array = new Uint8Array(bytes.length);
  for (let i = 0; i < bytes.length; i += 1) array[i] = bytes.charCodeAt(i);
  return new File([array], fileName, { type: 'image/png' });
}

/** The phone's share sheet with the picture - or, where files cannot be
 * shared (a computer's browser), the picture saved as a file. The sheet
 * closed without sending is just that. */
export async function shareSchedulePicture(canvas: HTMLCanvasElement, fileName: string, title: string): Promise<'shared' | 'saved' | 'cancelled'> {
  const file = pngFile(canvas, fileName);
  const nav = navigator as Navigator & { canShare?: (data: ShareData) => boolean };
  if (typeof nav.share === 'function' && nav.canShare?.({ files: [file] })) {
    try {
      await nav.share({ files: [file], title });
      return 'shared';
    } catch (error: any) {
      if (error?.name === 'AbortError') return 'cancelled';
      // Not allowed this time (the tap's moment passed): saved instead.
    }
  }
  const url = URL.createObjectURL(file);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return 'saved';
}
