# Audio spectrum worker: WASAPI loopback capture of the default render device
# Output: one JSON line per ~80ms: {"spectrum":[16 numbers 0..1]}
# ASCII only on purpose (no BOM required).
$src = @'
using System;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Threading;

namespace AudioSpectrum
{
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class MMDeviceEnumeratorComObject { }

    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
        int GetDevice(string id, out IMMDevice device);
        int RegisterEndpointNotificationCallback(IntPtr client);
        int UnregisterEndpointNotificationCallback(IntPtr client);
    }

    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice
    {
        int Activate(ref Guid iid, int clsCtx, IntPtr activationParams,
                     [MarshalAs(UnmanagedType.IUnknown)] out object iface);
        int OpenPropertyStore(int access, out IntPtr props);
        int GetId(out IntPtr id);
        int GetState(out int state);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    public struct WAVEFORMATEX
    {
        public short wFormatTag;
        public short nChannels;
        public int nSamplesPerSec;
        public int nAvgBytesPerSec;
        public short nBlockAlign;
        public short wBitsPerSample;
        public short cbSize;
    }

    [Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioClient
    {
        int Initialize(int shareMode, int streamFlags, long hnsBufferDuration, long hnsPeriodicity,
                       IntPtr format, IntPtr audioSessionGuid);
        int GetBufferSize(out int numBufferFrames);
        int GetStreamLatency(out long latency);
        int GetCurrentPadding(out int numPaddingFrames);
        int IsFormatSupported(int shareMode, ref WAVEFORMATEX format, out IntPtr closestMatch);
        int GetMixFormat(out IntPtr deviceFormat);
        int GetDevicePeriod(out long defaultDevicePeriod, out long minimumDevicePeriod);
        int Start();
        int Stop();
        int Reset();
        int SetEventHandle(IntPtr eventHandle);
        int GetService(ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object service);
    }

    [Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioCaptureClient
    {
        int GetBuffer(out IntPtr data, out int numFrames, out int flags,
                      out long devicePosition, out long qpcPosition);
        int ReleaseBuffer(int numFramesRead);
        int GetNextPacketSize(out int numFramesInNextPacket);
    }

    public static class Worker
    {
        const int N = 2048;
        const int BANDS = 16;

        static float[] ring = new float[16384];
        static int ringLen = 0;

        static void Append(float v)
        {
            if (ringLen >= ring.Length)
            {
                int half = ring.Length / 2;
                Array.Copy(ring, half, ring, 0, half);
                ringLen = half;
            }
            ring[ringLen++] = v;
        }

        static void Fft(float[] re, float[] im)
        {
            int n = re.Length;
            for (int i = 1, j = 0; i < n; i++)
            {
                int bit = n >> 1;
                for (; (j & bit) != 0; bit >>= 1) j ^= bit;
                j ^= bit;
                if (i < j)
                {
                    float t = re[i]; re[i] = re[j]; re[j] = t;
                    t = im[i]; im[i] = im[j]; im[j] = t;
                }
            }
            for (int len = 2; len <= n; len <<= 1)
            {
                double ang = -2.0 * Math.PI / len;
                double wr = Math.Cos(ang), wi = Math.Sin(ang);
                for (int i = 0; i < n; i += len)
                {
                    double cr = 1.0, ci = 0.0;
                    int half = len >> 1;
                    for (int k = 0; k < half; k++)
                    {
                        int u = i + k, v = i + k + half;
                        double tr = re[v] * cr - im[v] * ci;
                        double ti = re[v] * ci + im[v] * cr;
                        re[v] = (float)(re[u] - tr);
                        im[v] = (float)(im[u] - ti);
                        re[u] = (float)(re[u] + tr);
                        im[u] = (float)(im[u] + ti);
                        double ncr = cr * wr - ci * wi;
                        ci = cr * wi + ci * wr;
                        cr = ncr;
                    }
                }
            }
        }

        static string Emit(float[] prev, int sr)
        {
            float[] re = new float[N];
            float[] im = new float[N];
            int start = ringLen > N ? ringLen - N : 0;
            int count = ringLen - start;
            int pad = N - count;
            for (int i = 0; i < count; i++)
            {
                double w = 0.5 - 0.5 * Math.Cos(2.0 * Math.PI * i / (count - 1));
                re[pad + i] = ring[start + i] * (float)w;
            }
            Fft(re, im);
            double[] edges = new double[BANDS + 1];
            for (int b = 0; b <= BANDS; b++)
                edges[b] = 40.0 * Math.Pow(16000.0 / 40.0, b / (double)BANDS);
            float[] outv = new float[BANDS];
            for (int b = 0; b < BANDS; b++)
            {
                int k0 = (int)Math.Ceiling(edges[b] * N / sr);
                int k1 = (int)Math.Floor(edges[b + 1] * N / sr);
                if (k0 < 1) k0 = 1;
                if (k1 < k0) k1 = k0;
                if (k1 > N / 2 - 1) k1 = N / 2 - 1;
                double sum = 0.0;
                int cnt = 0;
                for (int k = k0; k <= k1; k++)
                {
                    double mag = Math.Sqrt(re[k] * re[k] + im[k] * im[k]) * 2.0 / (N * 0.5);
                    sum += mag;
                    cnt++;
                }
                double avg = cnt > 0 ? sum / cnt : 0.0;
                double db = 20.0 * Math.Log10(avg + 1e-7);
                double v = (db + 72.0) / 62.0;
                if (v < 0) v = 0;
                if (v > 1) v = 1;
                float sm = Math.Max((float)v, prev[b] * 0.85f);
                outv[b] = sm;
                prev[b] = sm;
            }
            System.Text.StringBuilder sb = new System.Text.StringBuilder();
            sb.Append("{\"spectrum\":[");
            for (int b = 0; b < BANDS; b++)
            {
                if (b > 0) sb.Append(",");
                sb.Append(outv[b].ToString("0.000", CultureInfo.InvariantCulture));
            }
            sb.Append("]}");
            return sb.ToString();
        }

        static void AppendBuffer(IntPtr data, int frames, int channels, int bits, bool isFloat)
        {
            if (data == IntPtr.Zero || frames <= 0) return;
            if (isFloat && bits == 32)
            {
                float[] buf = new float[frames * channels];
                Marshal.Copy(data, buf, 0, buf.Length);
                for (int i = 0; i < frames; i++)
                {
                    float m = 0;
                    for (int c = 0; c < channels; c++) m += buf[i * channels + c];
                    Append(m / channels);
                }
            }
            else if (bits == 16)
            {
                short[] buf = new short[frames * channels];
                Marshal.Copy(data, buf, 0, buf.Length);
                for (int i = 0; i < frames; i++)
                {
                    float m = 0;
                    for (int c = 0; c < channels; c++) m += buf[i * channels + c] / 32768f;
                    Append(m / channels);
                }
            }
            else
            {
                int bytes = bits / 8;
                byte[] buf = new byte[frames * channels * bytes];
                Marshal.Copy(data, buf, 0, buf.Length);
                for (int i = 0; i < frames; i++)
                {
                    float m = 0;
                    for (int c = 0; c < channels; c++)
                    {
                        int off = (i * channels + c) * bytes;
                        int v = 0;
                        if (bytes >= 2) v = (short)(buf[off] | (buf[off + 1] << 8));
                        m += v / 32768f;
                    }
                    Append(m / channels);
                }
            }
        }

        static string DeviceId(IMMDevice d)
        {
            try
            {
                IntPtr p;
                if (d.GetId(out p) == 0 && p != IntPtr.Zero)
                {
                    string s = Marshal.PtrToStringUni(p);
                    Marshal.FreeCoTaskMem(p);
                    return s;
                }
            }
            catch { }
            return null;
        }

        static void RunOnce()
        {
            Guid iidClient = new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2");
            Guid iidCapture = new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317");
            IMMDeviceEnumerator en = (IMMDeviceEnumerator)new MMDeviceEnumeratorComObject();
            IMMDevice dev;
            Console.Error.WriteLine("step: enumerator ok");
            int hr = en.GetDefaultAudioEndpoint(0, 0, out dev);
            if (hr != 0) throw new Exception("GetDefaultAudioEndpoint 0x" + hr.ToString("X8"));
            string devId = DeviceId(dev);
            Console.Error.WriteLine("step: default endpoint ok");
            object o;
            hr = dev.Activate(ref iidClient, 23, IntPtr.Zero, out o);
            if (hr != 0) throw new Exception("Activate IAudioClient 0x" + hr.ToString("X8"));
            IAudioClient client = (IAudioClient)o;
            Console.Error.WriteLine("step: activate ok");

            IntPtr pFmt;
            hr = client.GetMixFormat(out pFmt);
            if (hr != 0) throw new Exception("GetMixFormat 0x" + hr.ToString("X8"));
            WAVEFORMATEX wfx = (WAVEFORMATEX)Marshal.PtrToStructure(pFmt, typeof(WAVEFORMATEX));
            Console.Error.WriteLine("step: mixformat tag=" + wfx.wFormatTag + " ch=" + wfx.nChannels + " bits=" + wfx.wBitsPerSample + " sr=" + wfx.nSamplesPerSec + " cb=" + wfx.cbSize);
            bool isFloat = false;
            if (wfx.wFormatTag == 3) isFloat = true;
            else if ((ushort)wfx.wFormatTag == 0xFFFE)
            {
                byte[] sub = new byte[16];
                Marshal.Copy(new IntPtr(pFmt.ToInt64() + 24), sub, 0, 16);
                int data1 = sub[0] | (sub[1] << 8) | (sub[2] << 16) | (sub[3] << 24);
                isFloat = (data1 == 3);
            }
            int channels = wfx.nChannels;
            int bits = wfx.wBitsPerSample;
            int sr = wfx.nSamplesPerSec;
            hr = client.Initialize(0, 0x00020000, 0, 0, pFmt, IntPtr.Zero);
            if (hr != 0) throw new Exception("Initialize loopback 0x" + hr.ToString("X8"));
            Console.Error.WriteLine("step: initialize ok");
            object co;
            hr = client.GetService(ref iidCapture, out co);
            if (hr != 0) throw new Exception("GetService capture 0x" + hr.ToString("X8"));
            IAudioCaptureClient cap = (IAudioCaptureClient)co;
            Console.Error.WriteLine("step: getservice ok");
            hr = client.Start();
            if (hr != 0) throw new Exception("Start 0x" + hr.ToString("X8"));
            Console.Error.WriteLine("step: start ok");

            float[] prev = new float[BANDS];
            DateTime lastOut = DateTime.UtcNow;
            DateTime lastDevCheck = DateTime.UtcNow;
            while (true)
            {
                int packet;
                cap.GetNextPacketSize(out packet);
                while (packet > 0)
                {
                    IntPtr data;
                    int frames, flags;
                    long devPos, qpcPos;
                    hr = cap.GetBuffer(out data, out frames, out flags, out devPos, out qpcPos);
                    if (hr != 0) break;
                    if (frames > 0)
                    {
                        if ((flags & 2) != 0)
                        {
                            for (int i = 0; i < frames; i++) Append(0f);
                        }
                        else
                        {
                            AppendBuffer(data, frames, channels, bits, isFloat);
                        }
                    }
                    cap.ReleaseBuffer(frames);
                    cap.GetNextPacketSize(out packet);
                }
                double elapsed = (DateTime.UtcNow - lastOut).TotalMilliseconds;
                if (elapsed >= 80.0)
                {
                    lastOut = DateTime.UtcNow;
                    Console.WriteLine(Emit(prev, sr));
                    Console.Out.Flush();
                }
                // Rebind when the system default playback device changes:
                // loopback on the old endpoint only delivers silence forever.
                if ((DateTime.UtcNow - lastDevCheck).TotalMilliseconds >= 1000.0)
                {
                    lastDevCheck = DateTime.UtcNow;
                    IMMDevice cur;
                    if (en.GetDefaultAudioEndpoint(0, 0, out cur) == 0)
                    {
                        string curId = DeviceId(cur);
                        if (curId != null && devId != null && curId != devId)
                        {
                            Console.Error.WriteLine("default endpoint changed, reinitializing");
                            Thread.Sleep(150);
                            return;
                        }
                    }
                }
                Thread.Sleep(35);
            }
        }

        public static void Run()
        {
            while (true)
            {
                try
                {
                    RunOnce();
                }
                catch (Exception e)
                {
                    Console.Error.WriteLine("spectrum worker error: " + e.Message);
                    Thread.Sleep(2000);
                }
            }
        }
    }
}
'@
Add-Type -TypeDefinition $src -Language CSharp
[AudioSpectrum.Worker]::Run()
