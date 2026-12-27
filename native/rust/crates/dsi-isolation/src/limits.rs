//! What one run may use. A value outside its range is refused and never adjusted.
use crate::refusal;
use dsi_contracts::error::Result;
use dsi_policy::shapes::as_count;
use serde_json::{Map, Value};

const MB: i64 = 1_048_576;

macro_rules! limits {
    ($($(#[$doc:meta])* $name:ident: $min:expr, $max:expr, $default:expr;)*) => {
        /// The limits of one run.
        #[derive(Clone, Debug, PartialEq, Eq)]
        pub struct Limits { $($(#[$doc])* pub $name: i64,)* }
        impl Default for Limits {
            fn default() -> Self { Self { $($name: $default,)* } }
        }
        impl Limits {
            /// Refuses a value outside its range.
            pub fn checked(self) -> Result<Self> {
                $(if !($min..=$max).contains(&self.$name) { return Err(refusal("limit_out_of_range", stringify!($name))); })*
                Ok(self)
            }
            /// The defaults with the fields of `over`. An unknown field is refused.
            pub fn from_value(over: &Value) -> Result<Self> {
                let mut l = Self::default();
                for (k, v) in over.as_object().ok_or_else(|| refusal("limit_unknown", ""))? {
                    let n = match k.as_str() { $(stringify!($name) => &mut l.$name,)* _ => return Err(refusal("limit_unknown", k.as_str())) };
                    *n = as_count(v).ok_or_else(|| refusal("limit_out_of_range", k.as_str()))?;
                }
                l.checked()
            }
            /// The limits as a record.
            #[must_use]
            pub fn to_value(&self) -> Value {
                let mut m = Map::new();
                $(m.insert(stringify!($name).to_owned(), self.$name.into());)*
                Value::Object(m)
            }
        }
    };
}
limits! {
    /// Memory of all processes together.
    memory_bytes: 32 * MB, 4096 * MB, 512 * MB;
    /// Processes and threads at once.
    processes: 2, 512, 64;
    /// Share of the CPU in thousandths of one core.
    cpu_millicores: 100, 4000, 1000;
    /// CPU time of all processes together.
    cpu_ms: 100, 1_800_000, 60_000;
    /// Time on the clock.
    wall_ms: 100, 3_600_000, 60_000;
    /// Size of `/tmp`.
    tmp_bytes: 65_536, 256 * MB, 32 * MB;
    /// Size of one file.
    file_bytes: 1024, 256 * MB, 64 * MB;
    /// Open files of one process.
    open_files: 16, 4096, 256;
    /// Standard output, and the same again for standard error.
    output_bytes: 1024, 16 * MB, MB;
}
