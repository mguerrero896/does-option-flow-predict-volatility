//! The fixed grid and its per-slot rank over canonical Python values.

use std::cmp::Ordering;

use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyDate, PyDateAccess, PyDict, PyString, PyTuple, PyType};

use crate::{CandidateFields, primitive_number};

const BUCKET_NAMES: [&str; 3] = ["short", "medium", "long"];
const BUCKET_BOUNDS: [(i32, i32); 3] = [(7, 21), (30, 60), (90, 180)];
const TARGETS: [f64; 5] = [0.95, 0.975, 1.0, 1.025, 1.05];
const LIMIT: f64 = 0.04;
const SIDES: usize = 2;
const BUCKET_SIZE: usize = TARGETS.len() * SIDES;
const GRID_SIZE: usize = BUCKET_NAMES.len() * BUCKET_SIZE;

struct Winner<'py> {
    distance: f64,
    twice_mid_distance: i32,
    dte: i32,
    strike: f64,
    contract_id: Bound<'py, PyAny>,
    expiry: Bound<'py, PyAny>,
    side: Bound<'py, PyAny>,
    moneyness: f64,
}

impl Winner<'_> {
    fn compare_numeric(&self, distance: f64, midpoint: i32, dte: i32, strike: f64) -> Ordering {
        distance
            .total_cmp(&self.distance)
            .then_with(|| midpoint.cmp(&self.twice_mid_distance))
            .then_with(|| dte.cmp(&self.dte))
            .then_with(|| strike.total_cmp(&self.strike))
    }
}

fn slot_bucket(dte: i32) -> Option<(usize, i32)> {
    BUCKET_BOUNDS
        .iter()
        .enumerate()
        .find_map(|(idx, &(lo, hi))| (lo <= dte && dte <= hi).then_some((idx, lo + hi)))
}

fn gregorian_ordinal(year: i32, month: u8, day: u8) -> i32 {
    const DAYS_BEFORE_MONTH: [i32; 12] = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
    let prior_years = year - 1;
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    365 * prior_years + prior_years / 4 - prior_years / 100
        + prior_years / 400
        + DAYS_BEFORE_MONTH[usize::from(month - 1)]
        + i32::from(leap && month > 2)
        + i32::from(day)
}

fn date_ordinal(date: &Bound<'_, PyDate>) -> i32 {
    gregorian_ordinal(date.get_year(), date.get_month(), date.get_day())
}

pub(crate) fn select<'py>(
    unique: &Bound<'py, PyDict>,
    asset: &Bound<'py, PyString>,
    as_of: &Bound<'py, PyDate>,
    spot: f64,
    selected_type: &Bound<'py, PyType>,
    fields: &CandidateFields<'py>,
) -> PyResult<Option<Bound<'py, PyTuple>>> {
    let py = unique.py();
    let as_of_ordinal = date_ordinal(as_of);
    let mut ranks: [Option<Winner<'py>>; GRID_SIZE] = std::array::from_fn(|_| None);
    let call = intern!(py, "call");
    let put = intern!(py, "put");

    for (_, candidate) in unique.iter() {
        let Ok(underlying) = candidate.getattr(fields.underlying) else {
            return Ok(None);
        };
        if !underlying.is_exact_instance_of::<PyString>() {
            return Ok(None);
        }
        if !underlying.is(asset) && !underlying.eq(asset)? {
            continue;
        }

        let Ok(expiry) = candidate.getattr(fields.expiry) else {
            return Ok(None);
        };
        let Ok(exact_expiry) = expiry.cast_exact::<PyDate>() else {
            return Ok(None);
        };
        let dte = date_ordinal(exact_expiry) - as_of_ordinal;
        let Some((bucket_idx, twice_midpoint)) = slot_bucket(dte) else {
            continue;
        };

        let Ok(strike) = candidate.getattr(fields.strike) else {
            return Ok(None);
        };
        // A nonfinite, nonpositive, or forged strike uses the original Python
        // semantics, in the original order of candidate identifiers.
        let Ok(Some(strike)) = primitive_number(&strike) else {
            return Ok(None);
        };
        if !strike.is_finite() || strike <= 0.0 {
            return Ok(None);
        }
        let moneyness = strike / spot;
        let twice_mid_distance = (2 * dte - twice_midpoint).abs();

        // Both operands are positive finite binary64. The quotient can underflow
        // to +0 or overflow to +infinity. Only filtered distances enter a rank.
        let distances = TARGETS.map(|target| (moneyness - target).abs());
        if distances.iter().all(|&distance| distance > LIMIT) {
            continue;
        }

        let Ok(side) = candidate.getattr(fields.side) else {
            return Ok(None);
        };
        if !side.is_exact_instance_of::<PyString>() {
            return Ok(None);
        }
        let side_idx = if side.is(call) || side.eq(call)? {
            0
        } else if side.is(put) || side.eq(put)? {
            1
        } else {
            return Ok(None);
        };

        // The dict key belongs to the first occurrence. The row from the last
        // identical occurrence supplies the objects carried through to output.
        let contract_id = candidate.getattr(fields.id)?;
        let base = bucket_idx * BUCKET_SIZE + side_idx;
        for (target_idx, distance) in distances.into_iter().enumerate() {
            if distance > LIMIT {
                continue;
            }
            let slot = &mut ranks[base + target_idx * SIDES];
            if let Some(winner) = slot {
                match winner.compare_numeric(distance, twice_mid_distance, dte, strike) {
                    Ordering::Greater => continue,
                    Ordering::Equal if !contract_id.lt(&winner.contract_id)? => continue,
                    _ => {}
                }
            }
            *slot = Some(Winner {
                distance,
                twice_mid_distance,
                dte,
                strike,
                contract_id: contract_id.clone(),
                expiry: expiry.clone(),
                side: side.clone(),
                moneyness,
            });
        }
    }

    let rows: PyResult<Vec<_>> = ranks
        .into_iter()
        .enumerate()
        .filter_map(|(slot, rank)| rank.map(|winner| (slot, winner)))
        .map(|(slot, winner)| {
            let bucket = BUCKET_NAMES[slot / BUCKET_SIZE];
            let target = TARGETS[(slot % BUCKET_SIZE) / SIDES];
            selected_type.call1((
                winner.contract_id,
                bucket,
                target,
                winner.side,
                winner.expiry,
                winner.strike,
                winner.dte,
                winner.moneyness,
            ))
        })
        .collect();
    Ok(Some(PyTuple::new(py, rows?)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bucket_edges_and_gaps() {
        for (dte, expected) in [
            (6, None),
            (7, Some((0, 28))),
            (21, Some((0, 28))),
            (22, None),
            (29, None),
            (30, Some((1, 90))),
            (60, Some((1, 90))),
            (61, None),
            (89, None),
            (90, Some((2, 270))),
            (180, Some((2, 270))),
            (181, None),
        ] {
            assert_eq!(slot_bucket(dte), expected);
        }
    }

    #[test]
    fn gregorian_calendar_boundaries() {
        assert_eq!(gregorian_ordinal(1, 1, 1), 1);
        assert_eq!(gregorian_ordinal(9999, 12, 31), 3_652_059);
        assert_eq!(
            gregorian_ordinal(1900, 3, 1) - gregorian_ordinal(1900, 2, 28),
            1
        );
        assert_eq!(
            gregorian_ordinal(2000, 3, 1) - gregorian_ordinal(2000, 2, 28),
            2
        );
    }
}
