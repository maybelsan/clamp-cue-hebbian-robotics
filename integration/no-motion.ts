// Offline sink for Desk Buddy's default actions. A receipt here only means
// that the local sink consumed the proposal. Only memory can start simulation.
export async function gesture() {
  return { ok: true, ms: 0 };
}
export function look() {}
