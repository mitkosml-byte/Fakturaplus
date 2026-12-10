// The PIN of „Моите пари“, while the app is open: kept in memory only, never
// stored on the device - closing the app asks for it again.
let current: string | null = null;

export const myMoneyPin = {
  get: (): string | null => current,
  set: (pin: string | null): void => {
    current = pin;
  },
};
