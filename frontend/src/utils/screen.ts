import type { Host } from "../types";

/** True when this host has everything the viewer needs (enabled + stored password). */
export function isScreenReady(host: Host): boolean {
  return Boolean(host.screen?.enabled && host.screen?.has_password);
}

/**
 * One explanation for every screen action in the UI.
 *
 * The action is always rendered so a newly added station never "loses" the
 * button; until it is configured the control is disabled and this hint says
 * why. Keep all screen gating here so future views stay consistent.
 */
export function screenActionHint(host: Host): string {
  const screen = host.screen;
  if (!screen) return "Screen viewing is not set up for this station";
  if (!screen.enabled) return "Screen viewing is turned off for this station";
  if (!screen.has_password) return "Screen viewing has no view-only password";
  return "View screen";
}
