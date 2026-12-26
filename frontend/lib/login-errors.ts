export type LoginErrorTone = "error" | "warning";

export interface LoginErrorPresentation {
  title: string;
  message: string;
  hint?: string;
  tone: LoginErrorTone;
}

/**
 * Produces distinct, clear user-facing error titles and guidance for every
 * login failure class: wrong password, timeout, portal down, portal changed,
 * and our own server error (plus CAPTCHA / rate limit / validation).
 */
export function getLoginErrorPresentation(
  code: string,
  rawMessage: string
): LoginErrorPresentation {
  const msg = rawMessage.trim();

  switch (code) {
    case "invalid_credentials":
      return {
        title: "Incorrect Roll Number or Password",
        message: msg || "Incorrect roll number or password.",
        hint: "Wrong passwords are never retried automatically. PSG Tech locks accounts after 5 consecutive wrong attempts.",
        tone: "error",
      };

    case "portal_slow":
    case "portal_timeout":
      return {
        title: "Studzone Timed Out",
        message:
          msg ||
          "PSG Tech Studzone took too long to respond. Please try again in a moment.",
        hint: "This was a timeout — not a wrong password, so it did not count toward your failed-login limit.",
        tone: "warning",
      };

    case "portal_unavailable":
    case "portal_busy":
      return {
        title: "Studzone Portal Is Down",
        message:
          msg ||
          "PSG Tech Studzone appears to be down or unreachable right now. Please try again shortly.",
        hint: "Check whether ecampus.psgtech.ac.in opens directly, or try again in a few minutes.",
        tone: "warning",
      };

    case "portal_changed":
      return {
        title: "Studzone Login Page Changed",
        message:
          msg ||
          "PSG Tech Studzone's login page appears to have changed, so CampusOS could not sign in automatically.",
        hint: "CampusOS needs an update to match the college portal's new login fields or URL.",
        tone: "warning",
      };

    case "internal_error":
    case "encryption_unconfigured":
      return {
        title: "CampusOS Server Error",
        message:
          msg ||
          "Something went wrong on the CampusOS server while signing you in. Please try again shortly.",
        hint: "This issue is on our server — not your password or PSG Tech Studzone.",
        tone: "error",
      };

    case "backend_unreachable":
    case "network":
      return {
        title: "Cannot Reach CampusOS Server",
        message:
          msg ||
          "Could not reach the CampusOS server right now. Please check your connection and try again.",
        hint: "Check your network connection or wait a moment if the server is restarting.",
        tone: "warning",
      };

    case "captcha_required":
      return {
        title: "Portal CAPTCHA Required",
        message:
          msg ||
          "A CAPTCHA challenge appeared on the college portal. Automatic login cannot proceed.",
        hint: "CampusOS never bypasses CAPTCHAs. Please sign in on the official portal first.",
        tone: "warning",
      };

    case "portal_throttled":
      return {
        title: "Studzone Temporarily Busy",
        message:
          msg ||
          "The college portal is temporarily rate-limiting requests. Please wait before trying again.",
        hint: "Paused automatically to respect college portal limits.",
        tone: "warning",
      };

    case "rate_limited":
      return {
        title: "Too Many Failed Attempts",
        message: msg || "Too many failed login attempts. Please wait before trying again.",
        hint: "Temporary cooldown to protect your PSG Tech account from lockout.",
        tone: "warning",
      };

    case "consent_required":
      return {
        title: "Privacy Consent Required",
        message:
          msg || "Please review and accept the Privacy Policy before signing in.",
        tone: "warning",
      };

    case "login_in_progress":
      return {
        title: "Sign-In Already Running",
        message:
          msg ||
          "A sign-in for this roll number is already in progress. Please wait a moment.",
        tone: "warning",
      };

    default:
      return {
        title: "Sign-In Could Not Complete",
        message: msg || "Unable to complete sign-in right now. Please try again.",
        tone: "error",
      };
  }
}
