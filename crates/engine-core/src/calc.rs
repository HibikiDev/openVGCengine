






















use crate::action::{Action, Actor};
use crate::battle::Battle;
use crate::legal::{self, MOVE_ACTIONS};
use crate::pending::Pending;
use crate::rng::Rng;


pub const ROLLS: u64 = 2;
pub const MY_FEATURES: usize = 7;
pub const THREAT_FEATURES: usize = 2;
pub const MY_BLOCK: usize = 2 * MOVE_ACTIONS * MY_FEATURES;
pub const THREAT_BLOCK: usize = 2 * 4 * 2 * THREAT_FEATURES;
pub const SPEED_BLOCK: usize = 2 * 2;
pub const CALC_FEATURES: usize = MY_BLOCK + THREAT_BLOCK + SPEED_BLOCK;


pub const fn my_index(slot: usize, action: usize, f: usize) -> usize {
    (slot * MOVE_ACTIONS + action) * MY_FEATURES + f
}


pub const fn threat_index(foe: usize, mv: usize, mine: usize, f: usize) -> usize {
    MY_BLOCK + ((foe * 4 + mv) * 2 + mine) * THREAT_FEATURES + f
}


pub const fn speed_index(mine: usize, foe: usize) -> usize {
    MY_BLOCK + THREAT_BLOCK + mine * 2 + foe
}



pub fn calc_features(world: &Battle, side: u8, out: &mut [f32; CALC_FEATURES]) {
    out.fill(0.0);
    if !matches!(world.pending, Pending::Turn) {
        return;
    }
    let mask = legal::side_mask(world, side);
    if !mask.to_move || mask.min_switches > 0 {
        return;
    }
    let mut w = *world;
    crate::turn::update_speed_cache(&mut w);
    let me = side as usize;
    let foe = 1 - me;
    let standing = |b: &Battle, s: usize, i: usize| !b.sides[s].active_mon(i).is_fainted();
    let speed = |b: &Battle, s: usize, i: usize| b.sides[s].active_mon(i).speed_cache;

    for i in 0..2 {
        for j in 0..2 {
            if standing(&w, me, i) && standing(&w, foe, j) {
                out[speed_index(i, j)] = order(speed(&w, me, i), speed(&w, foe, j));
            }
        }
    }

    for slot in 0..2usize {
        if !standing(&w, me, slot) {
            continue;
        }
        let plain = mask.slots[slot].plain_actions();
        for a in 0..MOVE_ACTIONS {
            if plain & (1 << a) == 0 {
                continue;
            }
            let action = legal::decode(&w, side, slot as u8, a, false);
            let r = simulate(&w, Actor { side, slot: slot as u8 }, action, seed(&w, side, slot, a));
            out[my_index(slot, a, 0)] = r.taken[foe][0];
            out[my_index(slot, a, 1)] = r.taken[foe][1];
            out[my_index(slot, a, 2)] = r.taken[me][1 - slot];
            out[my_index(slot, a, 3)] = r.ko[foe][0];
            out[my_index(slot, a, 4)] = r.ko[foe][1];
            let (priority, my_speed) = crate::turn::sort_key(&w, Actor { side, slot: slot as u8 }, action);
            for j in 0..2 {
                if standing(&w, foe, j) {
                    out[my_index(slot, a, 5 + j)] = match priority {
                        p if p > 0 => 1.0,
                        p if p < 0 => 0.0,
                        _ => order(my_speed, speed(&w, foe, j)),
                    };
                }
            }
        }
    }

    let foe_mask = legal::side_mask(&w, foe as u8);
    let open = w.rules().open_team_sheets;
    for j in 0..2usize {
        if !standing(&w, foe, j) || !foe_mask.to_move {
            continue;
        }
        let known = if open { 0b1111 } else { w.sides[foe].active_mon(j).moves_revealed };
        let plain = foe_mask.slots[j].plain_actions();
        for mv in 0..4usize {
            if known & (1 << mv) == 0 {
                continue;
            }
            for t in [legal::TARGET_FOE_A, legal::TARGET_FOE_B] {
                let a = legal::move_action(mv, t);
                if plain & (1 << a) == 0 {
                    continue;
                }
                let action = legal::decode(&w, foe as u8, j as u8, a, false);
                let r = simulate(&w, Actor { side: foe as u8, slot: j as u8 }, action, seed(&w, foe as u8, j, a) ^ 0x7468_7265_6174);
                for i in 0..2 {
                    let (d, k) = (r.taken[me][i], r.ko[me][i]);
                    let at = threat_index(j, mv, i, 0);
                    if d > out[at] || (d == out[at] && k > out[at + 1]) {
                        out[at] = d;
                        out[at + 1] = k;
                    }
                }
            }
        }
    }
}



fn order(a: i64, b: i64) -> f32 {
    match a.cmp(&b) {
        core::cmp::Ordering::Greater => 1.0,
        core::cmp::Ordering::Equal => 0.5,
        core::cmp::Ordering::Less => 0.0,
    }
}


fn seed(w: &Battle, side: u8, slot: usize, a: usize) -> u64 {
    (w.turn as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ ((side as u64) << 40) ^ ((slot as u64) << 32) ^ ((a as u64) << 16) ^ 0x6361_6c63
}

struct Outcome {

    taken: [[f32; 2]; 2],

    ko: [[f32; 2]; 2],
}


fn simulate(w: &Battle, actor: Actor, action: Action, seed: u64) -> Outcome {
    let mut out = Outcome { taken: [[0.0; 2]; 2], ko: [[0.0; 2]; 2] };
    let hp = |b: &Battle, s: usize, i: usize| b.sides[s].active_mon(i).hp;
    for r in 0..ROLLS {
        let mut b = *w;
        b.rng = Rng::new(seed.wrapping_add(r.wrapping_mul(0xD1B5_4A32_D192_ED03)));
        let before = [[hp(&b, 0, 0), hp(&b, 0, 1)], [hp(&b, 1, 0), hp(&b, 1, 1)]];
        let mut actions = [[Action::Pass; 2]; 2];
        actions[actor.side as usize][actor.slot as usize] = action;
        crate::turn::step(&mut b, actions);
        for s in 0..2 {
            for i in 0..2 {


                let idx = w.sides[s].active[i] as usize;
                let (h0, h1) = (before[s][i], b.sides[s].mons[idx].hp);
                if h0 > 0 && h1 < h0 {
                    out.taken[s][i] += (h0 - h1) as f32 / h0 as f32;
                    if h1 == 0 {
                        out.ko[s][i] += 1.0;
                    }
                }
            }
        }
    }
    for s in 0..2 {
        for i in 0..2 {
            out.taken[s][i] /= ROLLS as f32;
            out.ko[s][i] /= ROLLS as f32;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::turn::tests::{test_battle, test_mon};
    use engine_data::moves_table::move_ids;
    use engine_data::type_chart::Type;

    const N: Option<Type> = Some(Type::Normal);

    fn feats(b: &Battle, side: u8) -> [f32; CALC_FEATURES] {
        let mut out = [0.0; CALC_FEATURES];
        calc_features(b, side, &mut out);
        out
    }

    fn duel(my_spe: u16, foe_spe: u16) -> Battle {
        let me = test_mon([N, None], [100, 100, 100, 100, my_spe], [move_ids::TACKLE, move_ids::QUICKATTACK, 0, 0]);
        let foe = test_mon([N, None], [100, 100, 100, 100, foe_spe], [move_ids::TACKLE, 0, 0, 0]);
        test_battle([me, me], [foe, foe], 7)
    }

    #[test]
    fn a_single_target_move_hurts_only_its_target() {
        let f = feats(&duel(100, 50), 0);
        let tackle_foe_a = legal::move_action(0, legal::TARGET_FOE_A);
        assert!(f[my_index(0, tackle_foe_a, 0)] > 0.0, "Tackle takes HP off foe 0");
        assert_eq!(f[my_index(0, tackle_foe_a, 1)], 0.0, "and none off foe 1");
        assert_eq!(f[my_index(0, tackle_foe_a, 2)], 0.0, "nor off my ally");
        assert_eq!(f[my_index(0, tackle_foe_a, 3)], 0.0, "no KO at full HP");
        let tackle_foe_b = legal::move_action(0, legal::TARGET_FOE_B);
        assert!(f[my_index(0, tackle_foe_b, 1)] > 0.0 && f[my_index(0, tackle_foe_b, 0)] == 0.0);
    }

    #[test]
    fn a_foe_at_low_hp_is_knocked_out() {
        let mut b = duel(100, 50);
        b.sides[1].mons[0].hp = 1;
        let f = feats(&b, 0);
        let a = legal::move_action(0, legal::TARGET_FOE_A);
        assert_eq!(f[my_index(0, a, 3)], 1.0, "every stream KOs");
        assert_eq!(f[my_index(0, a, 0)], 1.0, "the whole of its HP");
    }

    #[test]
    fn speed_order_and_trick_room() {
        let f = feats(&duel(100, 50), 0);
        assert_eq!(f[speed_index(0, 0)], 1.0, "faster mon first");
        assert_eq!(feats(&duel(50, 100), 0)[speed_index(0, 0)], 0.0);
        assert_eq!(feats(&duel(80, 80), 0)[speed_index(0, 0)], 0.5, "a tie");
        let mut tr = duel(100, 50);
        tr.field.trick_room_turns = 3;
        assert_eq!(feats(&tr, 0)[speed_index(0, 0)], 0.0, "Trick Room reverses it");
    }

    #[test]
    fn priority_goes_first_even_when_slower() {
        let f = feats(&duel(50, 100), 0);
        let tackle = legal::move_action(0, legal::TARGET_FOE_A);
        let quick = legal::move_action(1, legal::TARGET_FOE_A);
        assert_eq!(f[my_index(0, tackle, 5)], 0.0, "slower Tackle goes after");
        assert_eq!(f[my_index(0, quick, 5)], 1.0, "Quick Attack goes before");
    }

    #[test]
    fn threats_cover_known_moves_only_on_closed_sheets() {
        let mut b = duel(100, 50);
        let open = feats(&b, 0);
        assert!(open[threat_index(0, 0, 0, 0)] > 0.0, "open sheets: the foe's Tackle threatens my mon 0");
        b.format = crate::rules::Format::Gen5Vgc13;
        assert!(!b.rules().open_team_sheets);
        assert_eq!(feats(&b, 0)[threat_index(0, 0, 0, 0)], 0.0, "closed sheets: an unrevealed move is unknown");
        b.sides[1].mons[0].moves_revealed = 0b0001;
        assert!(feats(&b, 0)[threat_index(0, 0, 0, 0)] > 0.0, "once revealed it counts");
    }

    #[test]
    fn deterministic_and_blind_to_the_battle_rng() {
        let a = duel(100, 50);
        let mut b = a;
        b.rng = Rng::new(12345);
        assert_eq!(feats(&a, 0), feats(&a, 0));
        assert_eq!(feats(&a, 0), feats(&b, 0), "the battle's own RNG state never enters");
    }

    #[test]
    fn a_switch_request_has_no_features() {
        let mut b = duel(100, 50);
        b.pending = Pending::ForcedSwitch { side0: true, side1: false };
        assert!(feats(&b, 0).iter().all(|&x| x == 0.0));
    }
}
