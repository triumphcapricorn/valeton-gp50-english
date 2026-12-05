# GP-50 flasher: sends a firmware plan to the pedal's bootloader using the same protocol as Valeton Suite.
# The pedal must be in recovery mode (hold PARA + Footswitch A while powering on), Valeton Suite closed,
# and Windows MIDI in legacy mode.
# Usage: powershell -ExecutionPolicy Bypass -File .\gp50-flash.ps1 -Plan .\gp50-official-v110.plan
param([Parameter(Mandatory=$true)][string]$Plan)

$cs = @"
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.Threading;
using System.Text;

public static class GPF {
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct MIDIOUTCAPS { public ushort wMid; public ushort wPid; public uint vDriverVersion;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string szPname;
    public ushort wTechnology; public ushort wVoices; public ushort wNotes; public ushort wChannelMask; public uint dwSupport; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct MIDIINCAPS { public ushort wMid; public ushort wPid; public uint vDriverVersion;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string szPname; public uint dwSupport; }
  [DllImport("winmm.dll")] static extern uint midiOutGetNumDevs();
  [DllImport("winmm.dll")] static extern uint midiInGetNumDevs();
  [DllImport("winmm.dll", CharSet=CharSet.Unicode)] static extern uint midiOutGetDevCapsW(UIntPtr id, out MIDIOUTCAPS caps, uint size);
  [DllImport("winmm.dll", CharSet=CharSet.Unicode)] static extern uint midiInGetDevCapsW(UIntPtr id, out MIDIINCAPS caps, uint size);
  [DllImport("winmm.dll")] static extern uint midiOutOpen(out IntPtr h, uint id, IntPtr cb, IntPtr inst, uint flags);
  [DllImport("winmm.dll")] static extern uint midiInOpen(out IntPtr h, uint id, IntPtr cb, IntPtr inst, uint flags);
  [DllImport("winmm.dll")] static extern uint midiOutPrepareHeader(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiOutUnprepareHeader(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiOutLongMsg(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiInPrepareHeader(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiInUnprepareHeader(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiInAddBuffer(IntPtr h, IntPtr hdr, uint size);
  [DllImport("winmm.dll")] static extern uint midiInStart(IntPtr h);
  [DllImport("winmm.dll")] static extern uint midiInStop(IntPtr h);
  [DllImport("winmm.dll")] static extern uint midiInReset(IntPtr h);
  [DllImport("winmm.dll")] static extern uint midiInClose(IntPtr h);
  [DllImport("winmm.dll")] static extern uint midiOutClose(IntPtr h);

  const int HDR = 120, OFF_LEN = 8, OFF_REC = 12, OFF_FLAGS = 24, BUF = 512, NBUF = 64;
  static IntPtr hIn, hOut; static IntPtr[] inHdr = new IntPtr[NBUF];
  static IntPtr outHdr, outData;
  static Queue<byte[]> rx = new Queue<byte[]>();

  public static int FindIn(string n) { for (uint i = 0; i < midiInGetNumDevs(); i++) { MIDIINCAPS c; midiInGetDevCapsW((UIntPtr)i, out c, (uint)Marshal.SizeOf(typeof(MIDIINCAPS))); if (c.szPname.ToUpper().Contains(n)) return (int)i; } return -1; }
  public static int FindOut(string n) { for (uint i = 0; i < midiOutGetNumDevs(); i++) { MIDIOUTCAPS c; midiOutGetDevCapsW((UIntPtr)i, out c, (uint)Marshal.SizeOf(typeof(MIDIOUTCAPS))); if (c.szPname.ToUpper().Contains(n)) return (int)i; } return -1; }

  public static string Open(int inId, int outId) {
    uint r = midiOutOpen(out hOut, (uint)outId, IntPtr.Zero, IntPtr.Zero, 0); if (r != 0) return "midiOutOpen error " + r;
    r = midiInOpen(out hIn, (uint)inId, IntPtr.Zero, IntPtr.Zero, 0); if (r != 0) return "midiInOpen error " + r;
    for (int i = 0; i < NBUF; i++) {
      IntPtr h = Marshal.AllocHGlobal(HDR); for (int b = 0; b < HDR; b++) Marshal.WriteByte(h, b, 0);
      Marshal.WriteIntPtr(h, 0, Marshal.AllocHGlobal(BUF)); Marshal.WriteInt32(h, OFF_LEN, BUF);
      midiInPrepareHeader(hIn, h, HDR); midiInAddBuffer(hIn, h, HDR); inHdr[i] = h;
    }
    outHdr = Marshal.AllocHGlobal(HDR); outData = Marshal.AllocHGlobal(256);
    midiInStart(hIn); return "ok";
  }
  public static void Close() { midiInStop(hIn); midiInReset(hIn); midiInClose(hIn); midiOutClose(hOut); }

  static byte Crc8(List<byte> d) { byte c = 0; foreach (byte x in d) { c ^= x; for (int i = 0; i < 8; i++) c = (byte)(((c & 0x80) != 0) ? ((c << 1) ^ 0x07) : (c << 1)); } return c; }
  public static ushort Modbus(byte[] d, int off, int len) { ushort c = 0xFFFF; for (int i = off; i < off + len; i++) { c ^= d[i]; for (int k = 0; k < 8; k++) c = (ushort)(((c & 1) != 0) ? ((c >> 1) ^ 0xA001) : (c >> 1)); } return c; }

  static void SendPacket(byte tot, byte seq, byte[] payload, int off, int len) {
    var body = new List<byte>(); body.Add(tot); body.Add(seq); body.Add((byte)len);
    for (int i = 0; i < len; i++) body.Add(payload[off + i]);
    byte crc = Crc8(body); body.Insert(0, crc);
    int n = 0; Marshal.WriteByte(outData, n++, 0xF0);
    foreach (byte b in body) { Marshal.WriteByte(outData, n++, (byte)(b >> 4)); Marshal.WriteByte(outData, n++, (byte)(b & 15)); }
    Marshal.WriteByte(outData, n++, 0xF7);
    for (int b = 0; b < HDR; b++) Marshal.WriteByte(outHdr, b, 0);
    Marshal.WriteIntPtr(outHdr, 0, outData); Marshal.WriteInt32(outHdr, OFF_LEN, n); Marshal.WriteInt32(outHdr, OFF_REC, n);
    midiOutPrepareHeader(hOut, outHdr, HDR); midiOutLongMsg(hOut, outHdr, HDR);
    var sw = System.Diagnostics.Stopwatch.StartNew();
    while ((Marshal.ReadInt32(outHdr, OFF_FLAGS) & 1) == 0 && sw.ElapsedMilliseconds < 2000) Thread.SpinWait(50);
    midiOutUnprepareHeader(hOut, outHdr, HDR);
  }
  public static void SendCmd(byte[] p) { SendPacket(1, 0, p, 0, p.Length); }

  static void Pump() {
    for (int i = 0; i < NBUF; i++) {
      IntPtr h = inHdr[i];
      if ((Marshal.ReadInt32(h, OFF_FLAGS) & 1) != 0) {
        int n = Marshal.ReadInt32(h, OFF_REC); byte[] raw = new byte[n]; Marshal.Copy(Marshal.ReadIntPtr(h, 0), raw, 0, n);
        midiInUnprepareHeader(hIn, h, HDR); Marshal.WriteInt32(h, OFF_REC, 0); Marshal.WriteInt32(h, OFF_FLAGS, 0);
        midiInPrepareHeader(hIn, h, HDR); midiInAddBuffer(hIn, h, HDR);
        if (n >= 10 && raw[0] == 0xF0) {
          var b = new List<byte>(); for (int k = 1; k + 1 < n - 1; k += 2) b.Add((byte)((raw[k] << 4) | raw[k + 1]));
          if (b.Count >= 4) rx.Enqueue(b.GetRange(4, Math.Min(b[3], b.Count - 4)).ToArray());
        }
      }
    }
  }
  // returns status byte of next "14 08 xx" reply, or -1 on timeout
  public static int WaitStatus(int ms) {
    var sw = System.Diagnostics.Stopwatch.StartNew();
    while (sw.ElapsedMilliseconds < ms) {
      Pump();
      while (rx.Count > 0) { var p = rx.Dequeue(); if (p.Length >= 3 && p[0] == 0x14 && p[1] == 0x08) return p[2]; }
      Thread.SpinWait(200);
    }
    return -1;
  }
  public static void Drain() { Pump(); rx.Clear(); }

  // stream one section: "11 <type>" + data, 19-byte packets, ack each
  public static string SendSection(byte type, byte[] data, Action<int,int> progress) {
    byte[] st = new byte[data.Length + 2]; st[0] = 0x11; st[1] = type; Buffer.BlockCopy(data, 0, st, 2, data.Length);
    int L = st.Length; int pk = (L + 18) / 19;
    var ann = new List<byte> { 0x11, 0x61, type, 0x00, 0x00, 0x00 };
    ann.AddRange(BitConverter.GetBytes((uint)pk)); ann.AddRange(BitConverter.GetBytes((uint)L));
    Drain(); SendCmd(ann.ToArray());
    int s = WaitStatus(10000); if (s != 0) return "section announce rejected (status " + s + ")";
    byte seq = 0;
    for (int i = 0; i < pk; i++) {
      int off = i * 19; int len = Math.Min(19, L - off);
      SendPacket(0xFF, seq, st, off, len); seq++;
      s = WaitStatus(3000); if (s != 0) return "no OK for packet " + i + " of " + pk + " (status " + s + ")";
      if ((i & 511) == 0 || i == pk - 1) progress(i + 1, pk);
    }
    SendCmd(new byte[] { 0x11, 0x6E, type, 0x00 });
    s = WaitStatus(10000); if (s != 0) return "section end rejected (status " + s + ")";
    return "ok";
  }
}
"@
Add-Type -TypeDefinition $cs -Language CSharp

function Fail($m) { Write-Host "STOPPED: $m" -ForegroundColor Red; Write-Host "The pedal is still in recovery mode. Re-flash the official file with Valeton Suite to restore it." -ForegroundColor Yellow; try { [GPF]::Close() } catch {}; exit 1 }

# ---- load and verify plan ----
$bytes = [System.IO.File]::ReadAllBytes((Resolve-Path $Plan))
if ([System.Text.Encoding]::ASCII.GetString($bytes, 0, 8) -ne "GP50PLAN") { Write-Host "Not a GP-50 plan file"; exit 1 }
$ver = [System.Text.Encoding]::ASCII.GetString($bytes, 8, 4); $count = $bytes[12]; $p = 13
$sections = @()
for ($i = 0; $i -lt $count; $i++) {
  $t = $bytes[$p]; $len = [BitConverter]::ToUInt32($bytes, $p + 1); $crc = [BitConverter]::ToUInt16($bytes, $p + 5); $p += 7
  $data = New-Object byte[] $len; [Buffer]::BlockCopy($bytes, $p, $data, 0, $len); $p += $len
  $calc = [GPF]::Modbus($data, 0, $data.Length)
  if ($calc -ne $crc) { Write-Host ("Section {0} checksum mismatch - plan file damaged, nothing sent." -f [char]$t) -ForegroundColor Red; exit 1 }
  $sections += ,@($t, $data)
  Write-Host ("Section {0}: {1} bytes, checksum OK" -f [char]$t, $len)
}
Write-Host "Firmware version tag: $ver"

$inId = [GPF]::FindIn("GP-50"); $outId = [GPF]::FindOut("GP-50")
if ($inId -lt 0 -or $outId -lt 0) { Write-Host "GP-50 MIDI ports not found. Is the pedal in recovery mode and plugged in, with Valeton Suite closed?" -ForegroundColor Red; exit 1 }
$r = [GPF]::Open($inId, $outId); if ($r -ne "ok") { Write-Host "Could not open MIDI: $r" -ForegroundColor Red; exit 1 }
Write-Host "Connected (IN $inId / OUT $outId)"

# ---- handshake ----
$vb = [System.Text.Encoding]::ASCII.GetBytes($ver)
$hello = [byte[]](@(0x11, 0x69) + $vb + @(0x00))
$got = $false
for ($i = 0; $i -lt 20; $i++) { [GPF]::SendCmd($hello); $s = [GPF]::WaitStatus(300); if ($s -ge 0) { $got = $true } }
if (-not $got) { Write-Host "The pedal did not answer. Is it on the Firmware Update/Restore screen?" -ForegroundColor Red; [GPF]::Close(); exit 1 }
Start-Sleep -Milliseconds 1000
[GPF]::Drain(); [GPF]::SendCmd([byte[]](0x11, 0x60)); $s = [GPF]::WaitStatus(5000)
if ($s -ne 0) { Write-Host "Pedal refused to start the update (status $s). Nothing was written." -ForegroundColor Red; [GPF]::Close(); exit 1 }
Write-Host "Update started - DO NOT unplug the pedal until this says DONE." -ForegroundColor Yellow

$start = Get-Date
foreach ($sec in $sections) {
  $t = [byte]$sec[0]; $name = [char]$t
  $res = [GPF]::SendSection($t, $sec[1], [Action[int,int]]{ param($a,$b) Write-Progress -Activity "Flashing GP-50" -Status ("Section {0}: {1}/{2} packets" -f $name,$a,$b) -PercentComplete ([int](100*$a/$b)) })
  if ($res -ne "ok") { Fail "section $name - $res" }
  Write-Host ("Section {0} done" -f $name) -ForegroundColor Green
}
[GPF]::SendCmd([byte[]](0x11, 0x6E, 0x6E, 0x00)); $s = [GPF]::WaitStatus(10000)
[GPF]::Close()
Write-Host ("DONE in {0:N0} s (final status {1}). The pedal should restart by itself." -f ((Get-Date) - $start).TotalSeconds, $s) -ForegroundColor Green
