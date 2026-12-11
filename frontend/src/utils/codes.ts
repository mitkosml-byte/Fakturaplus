// Codes passed from one phone to another: a team's invitation, a code for
// the pilot (backend services/codes.py). A Bulgarian keyboard gives
// Cyrillic letters that look like the Latin ones (А, В, С, Е...) or sit on
// their keys (Б, Ц, Д, Ф); a space or a dash comes along; a whole message
// or the link gets pasted. All of it is read as meant.

const LATIN: Record<string, string> = {
  А: 'A', В: 'B', С: 'C', Е: 'E', Н: 'H', К: 'K', М: 'M', О: 'O',
  Р: 'P', Т: 'T', Х: 'X', У: 'Y', Б: 'B', Ц: 'C', Д: 'D', Ф: 'F',
};

// A code for the closed pilot: "P" and seven letters and digits that cannot
// be misread - never a team's invitation, whose codes are hexadecimal
// (backend services/pilot.py).
const PILOT_CODE = /^P[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{7}$/;
// A team's invitation: eight hexadecimal characters - an O, I or L typed
// in one can only be the 0 or 1 the server reads it as.
const INVITATION_CODE = /^[0-9A-FOIL]{8}$/;
const CODE_LENGTH = 8;

/** The code in capital Latin letters and digits, nothing else. */
export function cleanCode(raw: string): string {
  return raw.toUpperCase().replace(/[А-Я]/g, (ch) => LATIN[ch] ?? ch).replace(/[^A-Z0-9]/g, '');
}

export function isPilotCode(code: string): boolean {
  return PILOT_CODE.test(cleanCode(code));
}

/** A whole team invitation's code (not the pilot's) - worth looking up. */
export function isInvitationCode(code: string): boolean {
  const clean = cleanCode(code);
  return INVITATION_CODE.test(clean) && !PILOT_CODE.test(clean);
}

/** The code in what was typed or pasted: all of it when that is one code,
 * otherwise the first word in it - of a message, of the link - shaped like
 * one. */
export function codeFrom(raw: string): string {
  const whole = cleanCode(raw);
  if (whole.length <= CODE_LENGTH) return whole;
  for (const word of raw.split(/[\s:;,.!?()"'«»„“/=&]+/)) {
    const token = cleanCode(word);
    if (token.length === CODE_LENGTH && (INVITATION_CODE.test(token) || PILOT_CODE.test(token))) return token;
  }
  return whole;
}
