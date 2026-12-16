// Minimal Core Audio helper for system master volume / mute (no external deps).
// Usage: AudioHelper.exe get | set <0-100> | mute | unmute | toggle
// Output: one JSON line {"ok":true,"volume":<0-100>,"muted":<bool>}
using System;
using System.Runtime.InteropServices;

namespace TerminalDeck {
  enum EDataFlow { eRender = 0, eCapture = 1, eAll = 2 }
  enum ERole { eConsole = 0, eMultimedia = 1, eCommunications = 2 }

  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
  class MMDeviceEnumeratorComObject { }

  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(EDataFlow dataFlow, int dwStateMask, out IntPtr ppDevices);
    int GetDefaultAudioEndpoint(EDataFlow dataFlow, ERole role, out IMMDevice ppEndpoint);
    int GetDevice(string pwstrId, out IMMDevice ppDevice);
    int RegisterEndpointNotificationCallback(IntPtr pClient);
    int UnregisterEndpointNotificationCallback(IntPtr pClient);
  }

  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice {
    int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
    int OpenPropertyStore(int stgmAccess, out IntPtr ppProperties);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string ppstrId);
    int GetState(out int pdwState);
  }

  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr pNotify);
    int UnregisterControlChangeNotify(IntPtr pNotify);
    int GetChannelCount(out uint pnChannelCount);
    int SetMasterVolumeLevel(float fLevelDB, ref Guid pguidEventContext);
    int SetMasterVolumeLevelScalar(float fLevel, ref Guid pguidEventContext);
    int GetMasterVolumeLevel(out float pfLevelDB);
    int GetMasterVolumeLevelScalar(out float pfLevel);
    int SetChannelVolumeLevel(uint nChannel, float fLevelDB, ref Guid pguidEventContext);
    int SetChannelVolumeLevelScalar(uint nChannel, float fLevel, ref Guid pguidEventContext);
    int GetChannelVolumeLevel(uint nChannel, out float pfLevelDB);
    int GetChannelVolumeLevelScalar(uint nChannel, out float pfLevel);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, ref Guid pguidEventContext);
    int GetMute([MarshalAs(UnmanagedType.Bool)] out bool pbMute);
  }

  public static class Program {
    static IAudioEndpointVolume GetEndpoint() {
      var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumeratorComObject());
      IMMDevice dev;
      int hr = enumerator.GetDefaultAudioEndpoint(EDataFlow.eRender, ERole.eMultimedia, out dev);
      if (hr != 0) throw new COMException("GetDefaultAudioEndpoint failed", hr);
      Guid iid = typeof(IAudioEndpointVolume).GUID;
      object o;
      hr = dev.Activate(ref iid, 23 /* CLSCTX_ALL */, IntPtr.Zero, out o);
      if (hr != 0) throw new COMException("Activate failed", hr);
      return (IAudioEndpointVolume)o;
    }

    static string Esc(string s) { return (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\""); }

    public static int Main(string[] args) {
      try {
        string cmd = args.Length > 0 ? args[0].ToLowerInvariant() : "get";
        var ep = GetEndpoint();
        Guid ctx = Guid.Empty;
        if (cmd == "set") {
          if (args.Length < 2) throw new Exception("missing value");
          float v = float.Parse(args[1], System.Globalization.CultureInfo.InvariantCulture);
          if (v < 0) v = 0; if (v > 100) v = 100;
          int hr = ep.SetMasterVolumeLevelScalar(v / 100f, ref ctx);
          if (hr != 0) throw new COMException("SetMasterVolumeLevelScalar failed", hr);
        } else if (cmd == "mute" || cmd == "unmute") {
          int hr = ep.SetMute(cmd == "mute", ref ctx);
          if (hr != 0) throw new COMException("SetMute failed", hr);
        } else if (cmd == "toggle") {
          bool m; ep.GetMute(out m);
          int hr = ep.SetMute(!m, ref ctx);
          if (hr != 0) throw new COMException("SetMute failed", hr);
        }
        float level; ep.GetMasterVolumeLevelScalar(out level);
        bool muted; ep.GetMute(out muted);
        int pct = (int)Math.Round(level * 100f);
        if (pct < 0) pct = 0; if (pct > 100) pct = 100;
        Console.WriteLine("{\"ok\":true,\"volume\":" + pct + ",\"muted\":" + (muted ? "true" : "false") + "}");
        return 0;
      } catch (Exception e) {
        Console.WriteLine("{\"ok\":false,\"error\":\"" + Esc(e.Message) + "\"}");
        return 1;
      }
    }
  }
}
