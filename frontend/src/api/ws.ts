import type { WsEvent } from "../types";

export function openSocket(
  onMessage: (event: WsEvent) => void,
  onOpen?: () => void,
  onClose?: () => void,
): WebSocket {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${proto}://${window.location.host}/ws`);
  socket.onmessage = (message) => {
    try {
      onMessage(JSON.parse(message.data) as WsEvent);
    } catch {
      /* ignore malformed frames */
    }
  };
  socket.onopen = () => onOpen?.();
  socket.onclose = () => onClose?.();
  socket.onerror = () => {
    /* close handler drives reconnect */
  };
  return socket;
}
