import os, pty, select, signal, subprocess, sys, time, fcntl, termios, struct
def drive(args, script, size=(40, 120), timeout=90):
    """Start walls on a pseudo-terminal; script is a list of (wait_for, send)."""
    master, slave = pty.openpty()
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
    outer = ("import fcntl,os,sys,termios\nos.setsid(); fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
             "os.execv(sys.argv[1], sys.argv[1:])\n")
    proc = subprocess.Popen([sys.executable, "-c", outer, *args], stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    shown, steps, end = b"", list(script), time.time() + timeout
    while time.time() < end:
        ready = select.select([master], [], [], 0.3)[0]
        if ready:
            try: data = os.read(master, 65536)
            except OSError: break
            if not data: break
            shown += data
        if steps and (steps[0][0] is None or steps[0][0] in shown):
            action = steps.pop(0)[1]
            if callable(action): action(proc, master)
            else: os.write(master, action)
        if not ready and proc.poll() is not None: break
    try: rc = proc.wait(15)
    except subprocess.TimeoutExpired: proc.kill(); rc = "killed"
    os.close(master)
    return rc, shown.decode("utf-8", "replace")
