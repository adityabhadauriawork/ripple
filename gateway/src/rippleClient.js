import WebSocket from "ws";

/**
 * Simple request/response helper over WebSocket to the Python Ripple server.
 */
export function createRippleRpc(rippleWsUrl) {
  return async function sendRippleCommand(payload) {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(rippleWsUrl);
      const timer = setTimeout(() => {
        ws.terminate();
        reject(new Error("Ripple server request timed out"));
      }, 8000);

      ws.on("open", () => {
        ws.send(JSON.stringify(payload));
      });
      ws.on("message", (data) => {
        clearTimeout(timer);
        ws.close();
        try {
          resolve(JSON.parse(data.toString()));
        } catch (err) {
          reject(err);
        }
      });
      ws.on("error", (err) => {
        clearTimeout(timer);
        reject(err);
      });
    });
  };
}
