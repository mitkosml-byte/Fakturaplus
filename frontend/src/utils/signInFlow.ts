// Whether the login screen signed someone in just now. A link with a code
// (/login?code=...) opened by someone already signed in goes on to join
// with it; signed in on the login screen itself, the code was used there
// already and the person goes Home.
let fresh = false;

export function markFreshSignIn(): void {
  fresh = true;
}

export function takeFreshSignIn(): boolean {
  const was = fresh;
  fresh = false;
  return was;
}
