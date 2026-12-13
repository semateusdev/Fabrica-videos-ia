using System;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
using System.Windows.Forms;

namespace FabricaLauncher
{
    internal sealed class LauncherForm : Form
    {
        private readonly ServiceLauncher _launcher;
        private readonly Label _status;
        private readonly Label _detail;
        private readonly ProgressBar _progress;
        private readonly Button _open;
        private readonly Button _stop;
        private readonly Button _logs;
        private volatile bool _ready;
        private bool _stopOnClose;

        internal LauncherForm(string root)
        {
            _launcher = new ServiceLauncher(root);
            _launcher.StatusChanged += OnStatusChanged;

            Text = Program.ProductName;
            ClientSize = new Size(620, 360);
            MinimumSize = new Size(620, 360);
            MaximumSize = new Size(620, 360);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(9, 11, 12);
            ForeColor = Color.FromArgb(242, 247, 245);
            Font = new Font("Segoe UI", 9F, FontStyle.Regular, GraphicsUnit.Point);
            AutoScaleMode = AutoScaleMode.Dpi;

            Label accent = new Label();
            accent.BackColor = Color.FromArgb(146, 229, 190);
            accent.SetBounds(20, 20, 5, 62);
            Controls.Add(accent);

            Label title = new Label();
            title.Text = "FÁBRICA DE VÍDEOS";
            title.ForeColor = Color.FromArgb(217, 255, 237);
            title.Font = new Font("Segoe UI Semibold", 20F, FontStyle.Bold, GraphicsUnit.Point);
            title.AutoSize = true;
            title.Location = new Point(40, 16);
            Controls.Add(title);

            Label subtitle = new Label();
            subtitle.Text = "Colombia de Antaño · lanzador local";
            subtitle.ForeColor = Color.FromArgb(150, 165, 161);
            subtitle.AutoSize = true;
            subtitle.Location = new Point(43, 58);
            Controls.Add(subtitle);

            _status = new Label();
            _status.Text = "Iniciando la fábrica…";
            _status.ForeColor = Color.FromArgb(146, 229, 190);
            _status.Font = new Font("Segoe UI Semibold", 12F, FontStyle.Bold, GraphicsUnit.Point);
            _status.AutoSize = false;
            _status.SetBounds(20, 108, 580, 28);
            Controls.Add(_status);

            _detail = new Label();
            _detail.Text = "Comprobando el backend y preparando la interfaz web.";
            _detail.ForeColor = Color.FromArgb(178, 191, 187);
            _detail.AutoSize = false;
            _detail.SetBounds(20, 142, 580, 66);
            Controls.Add(_detail);

            _progress = new ProgressBar();
            _progress.SetBounds(20, 216, 580, 8);
            _progress.Style = ProgressBarStyle.Marquee;
            _progress.MarqueeAnimationSpeed = 24;
            Controls.Add(_progress);

            Label footer = new Label();
            footer.Text = "Los servicios seguirán activos si cierras esta ventana.";
            footer.ForeColor = Color.FromArgb(110, 126, 122);
            footer.AutoSize = true;
            footer.Location = new Point(20, 238);
            Controls.Add(footer);

            _open = CreateButton("Abrir interfaz", 20, 286, 160, true);
            _open.Enabled = false;
            _open.Click += delegate { Program.OpenInterface(this); };
            Controls.Add(_open);

            _stop = CreateButton("Detener fábrica", 196, 286, 160, false);
            _stop.Enabled = false;
            _stop.Click += OnStopClicked;
            Controls.Add(_stop);

            _logs = CreateButton("Ver registro", 372, 286, 130, false);
            _logs.Enabled = false;
            _logs.Click += delegate { OpenLogs(); };
            Controls.Add(_logs);

            Shown += delegate { BeginStart(); };
            FormClosing += OnFormClosing;
        }

        private static Button CreateButton(string text, int x, int y, int width, bool primary)
        {
            Button button = new Button();
            button.Text = text;
            button.SetBounds(x, y, width, 38);
            button.FlatStyle = FlatStyle.Flat;
            button.Cursor = Cursors.Hand;
            button.Font = new Font("Segoe UI Semibold", 9.5F, FontStyle.Bold, GraphicsUnit.Point);
            if (primary)
            {
                button.BackColor = Color.FromArgb(146, 229, 190);
                button.ForeColor = Color.FromArgb(9, 11, 12);
                button.FlatAppearance.BorderSize = 0;
            }
            else
            {
                button.BackColor = Color.FromArgb(20, 24, 25);
                button.ForeColor = Color.FromArgb(242, 247, 245);
                button.FlatAppearance.BorderColor = Color.FromArgb(40, 55, 53);
                button.FlatAppearance.BorderSize = 1;
            }
            return button;
        }

        private void BeginStart()
        {
            Thread thread = new Thread(StartWorker);
            thread.IsBackground = true;
            thread.Name = "FabricaLauncherStartup";
            thread.Start();
        }

        private void StartWorker()
        {
            try
            {
                _launcher.Start(TimeSpan.FromSeconds(150));
                SafeUi(delegate { ShowReady(); });
            }
            catch (Exception exception)
            {
                try { _launcher.Stop(); } catch { }
                SafeUi(delegate { ShowFailure(exception); });
            }
        }

        private void OnStatusChanged(string status)
        {
            SafeUi(delegate { if (!_ready) _status.Text = status; });
        }

        private void ShowReady()
        {
            if (IsDisposed) return;
            _ready = true;
            _progress.Style = ProgressBarStyle.Continuous;
            _progress.Value = 100;
            _progress.MarqueeAnimationSpeed = 0;
            string comfyLine;
            if (_launcher.ComfyReady)
            {
                _status.Text = "Fábrica en ejecución";
                _status.ForeColor = Color.FromArgb(146, 229, 190);
                comfyLine = "ComfyUI listo para generar videos.";
            }
            else
            {
                _status.Text = "Fábrica abierta; ComfyUI pendiente";
                _status.ForeColor = Color.FromArgb(242, 179, 109);
                comfyLine = "ComfyUI: " + (_launcher.ComfyWarning ?? "todavía no está disponible.");
            }
            _detail.Text = "Interfaz web: " + Program.FrontendUrl + Environment.NewLine +
                comfyLine + Environment.NewLine +
                "Los servicios seguirán activos si cierras esta ventana.";
            _open.Enabled = true;
            _stop.Enabled = true;
            _logs.Enabled = true;
            Program.OpenInterface(this);
        }

        private void ShowFailure(Exception exception)
        {
            if (IsDisposed) return;
            _progress.Style = ProgressBarStyle.Continuous;
            _progress.Value = 0;
            _progress.MarqueeAnimationSpeed = 0;
            _status.Text = "No se pudo iniciar la fábrica";
            _status.ForeColor = Color.FromArgb(242, 179, 109);
            _detail.Text = exception.Message + Environment.NewLine +
                "Registro: " + _launcher.LogDirectory;
            _open.Enabled = false;
            _stop.Text = "Cerrar";
            _stop.Enabled = true;
            _logs.Enabled = true;
        }

        private void OnStopClicked(object sender, EventArgs e)
        {
            if (!_ready)
            {
                Close();
                return;
            }

            _stop.Enabled = false;
            _stopOnClose = true;
            try { _launcher.Stop(); } catch { }
            Close();
        }

        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            if (!_ready && !_stopOnClose)
            {
                try { _launcher.Stop(); } catch { }
            }
        }

        private void OpenLogs()
        {
            try
            {
                ProcessStartInfo info = new ProcessStartInfo("explorer.exe",
                    "\"" + _launcher.LogDirectory + "\"");
                info.UseShellExecute = true;
                Process.Start(info);
            }
            catch (Exception exception)
            {
                MessageBox.Show(this, "No se pudo abrir la carpeta del registro:\n" +
                    _launcher.LogDirectory + "\n\n" + exception.Message,
                    Program.ProductName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void SafeUi(Action action)
        {
            if (IsDisposed || Disposing || !IsHandleCreated) return;
            try { BeginInvoke(action); }
            catch (InvalidOperationException) { }
        }
    }
}
