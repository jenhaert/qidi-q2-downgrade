"""Unit tests for the productive SSH host adapter (transport mocked)."""

import unittest
from unittest import mock

from q2m.host import HostConnectionError
from q2m.ssh_host import SSHHost


def make_host(**kwargs):
    defaults = dict(target="192.168.1.50", user="mks",
                    socket="/home/jensh/.ssh/qidi-q2-research.sock")
    defaults.update(kwargs)
    return SSHHost(**defaults)


class ArgvTests(unittest.TestCase):
    def test_controlmaster_socket_used(self):
        host = make_host()
        argv = host._base_argv()
        self.assertIn("ssh", argv)
        self.assertIn("-S", argv)
        self.assertEqual(argv[argv.index("-S") + 1],
                         "/home/jensh/.ssh/qidi-q2-research.sock")
        self.assertEqual(argv[-1], "mks@192.168.1.50")
        self.assertIn("BatchMode=yes", argv)

    def test_key_and_port_parameters(self):
        host = make_host(socket=None, identity="/tmp/testkey", port=2223,
                         user="root", target="127.0.0.1")
        argv = host._base_argv()
        self.assertIn("-i", argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/tmp/testkey")
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("-p") + 1], "2223")
        self.assertEqual(argv[-1], "root@127.0.0.1")
        self.assertNotIn("-S", argv)


class RunTests(unittest.TestCase):
    def test_exit_255_raises_connection_error(self):
        host = make_host()
        result = mock.Mock(returncode=255, stderr=b"ssh: connect refused")
        with mock.patch.object(host, "_run", wraps=None) if False else \
                mock.patch("subprocess.run", return_value=result):
            with self.assertRaises(HostConnectionError):
                host.exists("/home/qidi")

    def test_nonzero_non_255_raises_runtime_error(self):
        host = make_host()
        result = mock.Mock(returncode=1, stderr=b"ls: cannot access")
        with mock.patch("subprocess.run", return_value=result):
            with self.assertRaises(RuntimeError) as caught:
                host.listdir("/nope")
            self.assertNotIsInstance(caught.exception, HostConnectionError)

    def test_pre_command_hook_runs_before_each_command(self):
        host = make_host()
        seen = []
        host.pre_command_hook = lambda h, cmd: seen.append(cmd)
        result = mock.Mock(returncode=0, stdout=b"a\nb\n", stderr=b"")
        with mock.patch("subprocess.run", return_value=result) as run:
            host.listdir("/home")
            self.assertEqual(len(seen), 1)
            self.assertIn("ls -A1", seen[0])
            self.assertEqual(run.call_count, 1)


class PrimitiveTests(unittest.TestCase):
    def test_read_file_decodes_base64(self):
        import base64
        host = make_host()
        payload = base64.b64encode(b"\x00binary\xffdata").decode()
        result = mock.Mock(returncode=0, stdout=payload.encode(), stderr=b"")
        with mock.patch("subprocess.run", return_value=result):
            self.assertEqual(host.read_file("/x"), b"\x00binary\xffdata")

    def test_write_file_roundtrip_command(self):
        import base64
        host = make_host()
        result = mock.Mock(returncode=0, stdout=b"", stderr=b"")
        with mock.patch("subprocess.run", return_value=result) as run:
            host.write_file("/etc/systemd/system/x.service", "content\n")
            argv = run.call_args[0][0]
            remote = argv[-1]
            self.assertIn("mkdir -p /etc/systemd/system", remote)
            self.assertIn("base64 -d > /etc/systemd/system/x.service", remote)
            sent = base64.b64decode(run.call_args.kwargs["input"])
            self.assertEqual(sent, b"content\n")

    def test_is_dir_rejects_symlink(self):
        host = make_host()
        result = mock.Mock(returncode=1, stdout=b"", stderr=b"")
        with mock.patch("subprocess.run", return_value=result):
            self.assertFalse(host.is_dir("/home/mks"))  # symlink case

    def test_move_verifies_and_falls_back(self):
        host = make_host()
        # first call: mv; test -d returns 0 (leftover) -> cp+rm fallback
        outcomes = [
            mock.Mock(returncode=0, stdout=b"", stderr=b""),  # mkdir
            mock.Mock(returncode=0, stdout=b"", stderr=b""),  # mv
            mock.Mock(returncode=0, stdout=b"", stderr=b""),  # test -d -> yes
            mock.Mock(returncode=0, stdout=b"", stderr=b""),  # cp + rm
        ]
        with mock.patch("subprocess.run", side_effect=outcomes) as run:
            host.move("/home/qidi", "/root/q2_migration_backup/qidi")
            commands = [c.args[0][-1] for c in run.call_args_list]
            self.assertTrue(any(c.startswith("mv ") for c in commands))
            self.assertTrue(any("cp -a" in c for c in commands))

    def test_systemctl_uses_configured_command(self):
        host = make_host(systemctl_cmd=("sh", "/usr/local/bin/q2-systemctl"))
        result = mock.Mock(returncode=0, stdout=b"enabled\n", stderr=b"")
        with mock.patch("subprocess.run", return_value=result) as run:
            value = host.service_enabled("makerbase-client")
            self.assertEqual(value, "enabled")
            remote = run.call_args[0][0][-1]
            self.assertIn("q2-systemctl is-enabled makerbase-client", remote)

    def test_copy_tree_streams_tar_pipe(self):
        host = make_host()
        tar_result = mock.Mock(stdout=b"tarstream")
        ssh_result = mock.Mock(returncode=0, stderr=b"")
        with mock.patch("subprocess.run",
                        side_effect=[tar_result, ssh_result]) as run:
            host.copy_tree("/references/legacy-tree", "/home/mks")
            first = run.call_args_list[0].args[0]
            self.assertEqual(first[:3], ["tar", "-C", "/references/legacy-tree"])
            ssh_argv = run.call_args_list[1].args[0]
            self.assertIn("tar -C /home/mks -xpf -", ssh_argv[-1])
            self.assertEqual(run.call_args_list[1].kwargs["input"], b"tarstream")


if __name__ == "__main__":
    unittest.main()
