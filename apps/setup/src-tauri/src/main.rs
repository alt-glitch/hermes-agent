// No console window behind Setup on Windows release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    hermes_setup::run()
}
