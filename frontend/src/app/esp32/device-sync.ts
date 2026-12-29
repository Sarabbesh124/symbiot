type DeviceList = { devices: { id: string }[] };

export function createDeviceSync<T extends DeviceList>(options: {
  fetchSnapshot: () => Promise<T>;
  onSnapshot: (snapshot: T) => void;
  onError: (error: unknown) => void;
  onRemoval: (deviceId: string) => void;
}) {
  let revision = 0;
  let pending = false;
  let queued = false;
  let disposed = false;
  const removed = new Map<string, number>();

  async function sync(): Promise<void> {
    if (disposed) return;
    if (pending) {
      queued = true;
      return;
    }
    pending = true;
    const started = revision;
    try {
      const snapshot = await options.fetchSnapshot();
      if (disposed) return;
      for (const [id, removedAt] of removed) {
        // Only a request started after revocation can confirm a new grant.
        if (removedAt <= started && snapshot.devices.some((device) => device.id === id)) removed.delete(id);
      }
      options.onSnapshot({ ...snapshot, devices: snapshot.devices.filter((device) => !removed.has(device.id)) });
    } catch (error) {
      if (!disposed) options.onError(error);
    } finally {
      pending = false;
      if (!disposed && queued) {
        queued = false;
        void sync();
      }
    }
  }

  return {
    sync,
    removeAccess(deviceId: string) {
      if (disposed) return;
      removed.set(deviceId, ++revision);
      options.onRemoval(deviceId);
      void sync();
    },
    canAcceptEvent(deviceId: string) { return !disposed && !removed.has(deviceId); },
    dispose() { disposed = true; queued = false; },
  };
}
