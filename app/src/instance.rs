//! Keeps one window process per data folder and lets later launches talk to the first.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Request {
    Show,
    Quit,
}

#[cfg(windows)]
mod platform {
    use std::{
        ffi::OsStr,
        os::windows::ffi::OsStrExt as _,
        path::Path,
        ptr::null,
        time::{Duration, Instant},
    };

    use windows_sys::Win32::{
        Foundation::{CloseHandle, ERROR_ALREADY_EXISTS, GetLastError, HANDLE},
        System::Threading::{
            CreateEventW, EVENT_MODIFY_STATE, INFINITE, OpenEventW, SetEvent,
            WaitForMultipleObjects,
        },
        UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow},
    };

    use super::Request;

    /// Windows removes the events when this process ends, however it ends.
    pub struct Instance {
        show: HANDLE,
        quit: HANDLE,
    }

    // An event handle may be used from any thread.
    unsafe impl Send for Instance {}

    fn event_name(home: &Path, request: Request) -> Vec<u16> {
        let mut hash = 0xcbf2_9ce4_8422_2325_u64;
        for byte in home.to_string_lossy().to_lowercase().bytes() {
            hash = (hash ^ u64::from(byte)).wrapping_mul(0x0100_0000_01b3);
        }
        let name = format!("Local\\tmux-image-paste-ui-{hash:016x}-{request:?}");
        OsStr::new(&name).encode_wide().chain([0]).collect()
    }

    /// Signals the running instance. `false` when there is none.
    fn send(home: &Path, request: Request) -> bool {
        unsafe {
            let event = OpenEventW(EVENT_MODIFY_STATE, 0, event_name(home, request).as_ptr());
            if event.is_null() {
                return false;
            }
            SetEvent(event);
            CloseHandle(event);
        }
        true
    }

    fn is_running(home: &Path) -> bool {
        unsafe {
            let name = event_name(home, Request::Show);
            let event = OpenEventW(EVENT_MODIFY_STATE, 0, name.as_ptr());
            !event.is_null() && CloseHandle(event) != 0
        }
    }

    impl Instance {
        /// `None` when another process is running. It shows its window if `show` is set.
        pub fn claim(home: &Path, show: bool) -> Option<Self> {
            unsafe {
                // Created first, so that whoever finds "show" also finds "quit".
                let quit = CreateEventW(null(), 0, 0, event_name(home, Request::Quit).as_ptr());
                let name = event_name(home, Request::Show);
                let event = CreateEventW(null(), 0, 0, name.as_ptr());
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    CloseHandle(event);
                    CloseHandle(quit);
                    if show {
                        AllowSetForegroundWindow(ASFW_ANY);
                        send(home, Request::Show);
                    }
                    return None;
                }
                Some(Self { show: event, quit })
            }
        }

        /// Passes on what later launches ask for.
        pub fn listen(self, receive: impl Fn(Request) + Send + 'static) {
            std::thread::spawn(move || {
                let instance = self;
                let events = [instance.show, instance.quit];
                loop {
                    match unsafe { WaitForMultipleObjects(2, events.as_ptr(), 0, INFINITE) } {
                        0 => receive(Request::Show),
                        1 => receive(Request::Quit),
                        _ => return,
                    }
                }
            });
        }
    }

    /// Asks the running instance to quit and waits for its end. `false` if it is still there.
    pub fn quit_running(home: &Path, limit: Duration) -> bool {
        let start = Instant::now();
        if !send(home, Request::Quit) {
            return true;
        }
        while is_running(home) {
            if start.elapsed() > limit {
                return false;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        true
    }
}

#[cfg(not(windows))]
mod platform {
    use std::{
        fs::{self, DirBuilder, File},
        io::{Read as _, Write as _},
        os::unix::{
            fs::DirBuilderExt as _,
            net::{UnixListener, UnixStream},
        },
        path::Path,
        time::{Duration, Instant},
    };

    use super::Request;

    const LOCK: &str = "ui.lock";
    const SOCKET: &str = "ui.sock";

    /// The system releases the lock when this process ends, however it ends.
    pub struct Instance {
        lock: File,
        listener: Option<UnixListener>,
    }

    fn open_lock(home: &Path) -> std::io::Result<File> {
        File::options()
            .create(true)
            .truncate(false)
            .write(true)
            .open(home.join(LOCK))
    }

    fn is_running(home: &Path) -> bool {
        // Without the folder or the file nothing has ever run here.
        File::options()
            .write(true)
            .open(home.join(LOCK))
            .is_ok_and(|lock| lock.try_lock().is_err())
    }

    /// Tells the running instance. It may still be starting, so this tries for a moment.
    fn send(home: &Path, request: Request) {
        let message = match request {
            Request::Show => b's',
            Request::Quit => b'q',
        };
        for _ in 0..20 {
            if let Ok(mut stream) = UnixStream::connect(home.join(SOCKET))
                && stream.write_all(&[message]).is_ok()
            {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    impl Instance {
        /// `None` when another process is running. It shows its window if `show` is set.
        pub fn claim(home: &Path, show: bool) -> Option<Self> {
            let _ = DirBuilder::new().recursive(true).mode(0o700).create(home);
            // An unusable folder is reported by the engine; the window has to open for that.
            let lock = open_lock(home).or_else(|_| File::open("/dev/null")).ok()?;
            if lock.try_lock().is_err() {
                if show {
                    send(home, Request::Show);
                }
                return None;
            }
            // Holding the lock proves that a leftover socket belongs to nobody.
            let _ = fs::remove_file(home.join(SOCKET));
            let listener = UnixListener::bind(home.join(SOCKET)).ok();
            Some(Self { lock, listener })
        }

        /// Passes on what later launches ask for.
        pub fn listen(self, receive: impl Fn(Request) + Send + 'static) {
            std::thread::spawn(move || {
                let Self { lock, listener } = self;
                for mut stream in listener.iter().flat_map(UnixListener::incoming).flatten() {
                    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
                    let mut message = [0];
                    if stream.read_exact(&mut message).is_ok() {
                        match message[0] {
                            b's' => receive(Request::Show),
                            b'q' => receive(Request::Quit),
                            _ => {}
                        }
                    }
                }
                // Held until the process ends, even without a socket.
                std::mem::forget(lock);
            });
        }
    }

    /// Asks the running instance to quit and waits for its end. `false` if it is still there.
    pub fn quit_running(home: &Path, limit: Duration) -> bool {
        if !is_running(home) {
            return true;
        }
        let start = Instant::now();
        send(home, Request::Quit);
        while is_running(home) {
            if start.elapsed() > limit {
                return false;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        true
    }
}

pub use platform::{Instance, quit_running};

#[cfg(test)]
mod tests {
    use super::{Instance, Request, quit_running};
    use std::{sync::mpsc, time::Duration};

    #[test]
    fn later_launches_reach_the_first() {
        let home = std::env::temp_dir().join(format!("tip-instance-{}", std::process::id()));
        let limit = Duration::from_millis(300);
        // Nothing runs yet, so there is nothing to wait for.
        assert!(quit_running(&home, limit));

        let first = Instance::claim(&home, true).unwrap();
        let (sender, requests) = mpsc::channel();
        first.listen(move |request| sender.send(request).unwrap());
        // Starting at sign-in must not open the window.
        assert!(Instance::claim(&home, false).is_none());
        assert!(requests.recv_timeout(limit).is_err());

        let wait = Duration::from_secs(5);
        assert!(Instance::claim(&home, true).is_none());
        assert_eq!(requests.recv_timeout(wait).unwrap(), Request::Show);
        // The first is this very process, which does not end.
        assert!(!quit_running(&home, limit));
        assert_eq!(requests.recv_timeout(wait).unwrap(), Request::Quit);

        assert!(Instance::claim(&home.join("other"), true).is_some());
        let _ = std::fs::remove_dir_all(&home);
    }
}
