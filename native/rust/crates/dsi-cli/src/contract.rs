//! `dsi contract`: checks one JSON file.
use dsi_contracts::contract::{CONTRACTS, problems};
use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::json::parse;
use dsi_contracts::{DsiError, Kind, Result};

use crate::{Context, Io};

pub(crate) fn run(argv: &[String], context: &Context, io: &mut Io) -> Result<u8> {
    let [kind, file] = argv else { return fail(Kind::Usage, "expected_contract_and_file") };
    if !CONTRACTS.contains(&kind.as_str()) || file.is_empty() {
        return fail(Kind::Usage, "expected_contract_and_file");
    }
    let bytes = std::fs::read(context.dir.join(file)).map_err(|_| DsiError::new(Kind::Usage, "unreadable_json"))?;
    let value = parse(&bytes).map_err(|e| DsiError::with(Kind::Usage, "unreadable_json", e.code))?;
    let found = problems(kind, &value)?;
    if found.is_empty() {
        io.say("valid\n")?;
        return Ok(EXIT_OK);
    }
    io.say(&(found.join("\n") + "\n"))?;
    Ok(Kind::Failed.exit())
}
