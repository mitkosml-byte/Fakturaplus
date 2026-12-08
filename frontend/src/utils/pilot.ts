// A code for the closed pilot: "P" and seven letters and digits that cannot
// be misread - never a team's invitation, whose codes are hexadecimal
// (backend services/pilot.py).
const PILOT_CODE = /^P[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{7}$/;

export function isPilotCode(code: string): boolean {
  return PILOT_CODE.test(code.replace(/\s/g, '').toUpperCase());
}
