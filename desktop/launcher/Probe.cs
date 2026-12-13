using System;
using System.IO;
using System.Net;
using System.Net.Sockets;

namespace FabricaLauncher
{
    internal sealed class HttpResult
    {
        internal HttpResult(int status, string body)
        {
            Status = status;
            Body = body;
        }

        internal int Status { get; private set; }
        internal string Body { get; private set; }
        internal bool Success { get { return Status >= 200 && Status < 300; } }
    }

    internal static class Probe
    {
        internal static bool HttpOk(string url)
        {
            return Read(url, null) != null;
        }

        internal static bool HttpContains(string url, string marker)
        {
            string body = Read(url, marker);
            return body != null &&
                body.IndexOf(marker, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        internal static HttpResult Post(string url)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url);
                request.Method = "POST";
                request.ContentLength = 0;
                request.Timeout = 5000;
                request.ReadWriteTimeout = 5000;
                request.Proxy = null;
                request.UserAgent = "FabricaVideosLauncher/1.0";
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                using (StreamReader reader = new StreamReader(response.GetResponseStream()))
                {
                    return new HttpResult((int)response.StatusCode, reader.ReadToEnd());
                }
            }
            catch (WebException exception)
            {
                HttpWebResponse response = exception.Response as HttpWebResponse;
                if (response != null)
                {
                    using (response)
                    using (StreamReader reader = new StreamReader(response.GetResponseStream()))
                    {
                        return new HttpResult((int)response.StatusCode, reader.ReadToEnd());
                    }
                }
                return new HttpResult(0, exception.Message);
            }
            catch (Exception exception)
            {
                return new HttpResult(0, exception.Message);
            }
        }

        private static string Read(string url, string marker)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url);
                request.Method = "GET";
                request.Timeout = 1200;
                request.ReadWriteTimeout = 1200;
                request.Proxy = null;
                request.UserAgent = "FabricaVideosLauncher/1.0";
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                using (StreamReader reader = new StreamReader(response.GetResponseStream()))
                {
                    if ((int)response.StatusCode < 200 || (int)response.StatusCode >= 400) return null;
                    string body = reader.ReadToEnd();
                    return marker == null ? string.Empty : body;
                }
            }
            catch
            {
                return null;
            }
        }

        internal static bool PortOpen(int port)
        {
            TcpClient client = new TcpClient();
            try
            {
                IAsyncResult result = client.BeginConnect(IPAddress.Loopback, port, null, null);
                bool connected = result.AsyncWaitHandle.WaitOne(400, false);
                if (!connected) return false;
                client.EndConnect(result);
                return true;
            }
            catch { return false; }
            finally { client.Close(); }
        }
    }
}
