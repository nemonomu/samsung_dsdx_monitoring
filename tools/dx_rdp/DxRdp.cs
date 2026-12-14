using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class DxRdp
{
    const string Scheme = "dx-monitor-rdp";
    const string Key = @"Software\Classes\" + Scheme;
    const string Caption = "DX 원격 접속";
    // SHA-256 fingerprint of the website's public RSA modulus. No private key on the PC.
    const string Pin = "e030984880d4693df72ede722a0ad5680abfab5cb59b31ae2066cd96ea38096b";
    const string Pattern = @"\Adx-monitor-rdp://connect/(v1/(?:aws|gcp)/([0-9.]{7,15})/([0-9]{10}))/([a-zA-Z0-9_-]{342})/([a-zA-Z0-9_-]{342})\z";

    static byte[] Decode(string text)
    {
        return Convert.FromBase64String(text.Replace('-', '+').Replace('_', '/') + "==");
    }

    internal static string Verify(string uri, out bool isGcp)
    {
        isGcp = false;
        if (uri == null || uri.Length > 800) return null;
        Match m = Regex.Match(uri, Pattern, RegexOptions.CultureInvariant);
        if (!m.Success) return null;
        IPAddress ip;
        if (!IPAddress.TryParse(m.Groups[2].Value, out ip) || ip.ToString() != m.Groups[2].Value)
            return null;
        long age = DateTimeOffset.UtcNow.ToUnixTimeSeconds() - long.Parse(m.Groups[3].Value, CultureInfo.InvariantCulture);
        if (age < -30 || age > 90) return null;
        byte[] modulus = Decode(m.Groups[4].Value);
        using (SHA256 hash = SHA256.Create())
        {
            string value = BitConverter.ToString(hash.ComputeHash(modulus)).Replace("-", "");
            if (!value.Equals(Pin, StringComparison.OrdinalIgnoreCase)) return null;
        }
        using (RSA rsa = RSA.Create())
        {
            rsa.ImportParameters(new RSAParameters { Modulus = modulus, Exponent = new byte[] { 1, 0, 1 } });
            if (!rsa.VerifyData(Encoding.ASCII.GetBytes(m.Groups[1].Value), Decode(m.Groups[5].Value),
                                HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)) return null;
        }
        // Only trust the provider in a verified payload.
        isGcp = m.Groups[1].Value.StartsWith("v1/gcp/", StringComparison.Ordinal);
        return ip.ToString();
    }

    static bool IsWindowsName(string name)
    {
        return !String.IsNullOrEmpty(name) && Regex.IsMatch(name, @"\A[A-Za-z0-9_][A-Za-z0-9_.-]{0,19}\z");
    }

    internal static string Settings(string address, bool isGcp)
    {
        string user = "Administrator";
        if (isGcp)
        {
            // Only the local DX registration supplies the GCP Windows name.
            string local = Registry.GetValue(@"HKEY_CURRENT_USER\" + Key, "GcpWindowsUser", null) as string;
            if (IsWindowsName(local))
                user = local;
        }
        return "full address:s:" + address + "\r\nusername:s:" + user + "\r\n" +
               "prompt for credentials:i:1\r\nredirectclipboard:i:1\r\n" +
               "redirectprinters:i:1\r\nredirectsmartcards:i:1\r\nredirectwebauthn:i:1\r\n" +
               "redirectdrives:i:0\r\ndrivestoredirect:s:\r\n";
    }

    static void Connect(string address, bool isGcp)
    {
        string path = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N") + ".rdp");
        string windowsClient = Path.Combine(Environment.SystemDirectory, "mstsc.exe");
        try
        {
            using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new StreamWriter(file, Encoding.Unicode))
                writer.Write(Settings(address, isGcp));
            using (var client = Process.Start(new ProcessStartInfo(windowsClient, "\"" + path + "\"") {
                UseShellExecute = false, WorkingDirectory = Environment.SystemDirectory
            }))
                client.WaitForExit(30000);
        }
        finally
        {
            if (File.Exists(path)) File.Delete(path);
        }
    }

    static int Register(bool remove, string nameFile = null)
    {
        string gcpUser = null;
        if (nameFile != null)
        {
            gcpUser = File.ReadAllText(nameFile).Trim();
            if (!IsWindowsName(gcpUser)) throw new InvalidDataException();
        }
        string command = "\"" + Application.ExecutablePath + "\" \"%1\"";
        const string action = @"\shell\open\command";
        using (var existing = Registry.CurrentUser.OpenSubKey(Key))
        {
            if (existing != null && !String.Equals(Registry.GetValue(@"HKEY_CURRENT_USER\" + Key + action,
                    "", null) as string, command, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException();
            if (remove && existing == null) return 0;
        }
        string question = remove ? "이 PC에서 DX 원격 접속 링크 등록을 해제할까요?" :
            "이 PC의 현재 Windows 사용자에게 DX 원격 접속 링크를 등록할까요?\n\nDX에서 접속을 누르면 Windows 원격 데스크톱이 열립니다. 암호는 저장하지 않습니다.";
        if (gcpUser != null) question += "\nGCP에는 팀의 Windows 로그인 이름을 사용합니다.";
        if (MessageBox.Show(question, Caption, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            return 2;
        if (remove)
            Registry.CurrentUser.DeleteSubKeyTree(Key);
        else
        {
            using (var root = Registry.CurrentUser.CreateSubKey(Key))
            {
                root.SetValue("", "URL:DX Remote Desktop");
                root.SetValue("URL Protocol", "");
                if (gcpUser != null) root.SetValue("GcpWindowsUser", gcpUser);
                using (var open = root.CreateSubKey(@"shell\open\command"))
                    open.SetValue("", command);
            }
        }
        MessageBox.Show(remove ? "등록을 해제했습니다." : "등록했습니다. DX 인프라에서 접속을 누르세요.", Caption);
        return 0;
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            if (args.Length == 2 && args[0] == "--install") return Register(false, args[1]);
            if (args.Length != 1) return 1;
            if (args[0] == "--install" || args[0] == "--remove") return Register(args[0] == "--remove");
            // This fixed diagnostic never opens a connection or accepts a target.
            if (args[0] == Scheme + "://check/")
            {
                bool ready = File.Exists(Path.Combine(Environment.SystemDirectory, "mstsc.exe"));
                MessageBox.Show(ready
                    ? "등록 확인 완료\nDX에서 실행 중인 서버 옆의 접속을 누르세요."
                    : "등록된 도구는 열렸지만 Windows 원격 데스크톱을 찾을 수 없습니다. 사내 IT 담당자에게 문의하세요.",
                    Caption);
                return ready ? 0 : 1;
            }
            bool isGcp;
            string ip = Verify(args[0], out isGcp);
            if (ip == null)
            {
                MessageBox.Show("접속 링크가 만료되었거나 유효하지 않습니다. DX 인프라에서 다시 접속하세요.", Caption);
                return 1;
            }
            Connect(ip, isGcp);
            return 0;
        }
        catch
        {
            MessageBox.Show("DX 원격 접속을 열 수 없습니다. 이 PC의 등록 상태와 원격 데스크톱 사용 권한을 확인하세요.", Caption);
            return 1;
        }
    }
}
