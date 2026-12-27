//! The program behind `dsi anomalies`: `dsi-anomaly families|run|replay|bench`.
//! It reads one local file at most and sends nothing.
mod terminal;

fn main() -> std::process::ExitCode {
    terminal::command().into()
}
