import math
class FVCalculator:
    def __init__(self):
        self.payouts = {"R64": 0.0, "R32": 2.0, "S16": 4.0, "E8": 8.0, "F4": 16.0, "RUNNER": 32.0, "WINNER": 64.0}

    @staticmethod
    def calculate_quant_win_prob(score_diff, pregame_spread, mins_remaining):
        if mins_remaining <= 0:
            return 100.0 if score_diff > 0 else 0.0 if score_diff < 0 else 50.0
        expected_margin = score_diff + (pregame_spread * (mins_remaining / 40.0))
        live_stdev = 11.0 * math.sqrt(mins_remaining / 40.0)
        z_score = expected_margin / live_stdev
        return 0.5 * (1 + math.erf(z_score / math.sqrt(2))) * 100.0

    def calculate_live_fv(self, current_round, live_win_prob, pregame_fv,pregame_spread):
        rounds = list(self.payouts.keys())
        idx = rounds.index(current_round)
        next_idx = min(idx + 1, len(rounds) - 1)
        fv_lose = self.payouts[rounds[idx]]
# 1. Back-calculate what the market thought the win probability was BEFORE tip-off
        pregame_prob = self.calculate_quant_win_prob(0, pregame_spread, 40.0) / 100.0
        
        # 2. Extract the Implied Future EV (The true value of winning this specific game)
        if pregame_prob > 0:
            implied_future_ev = (pregame_fv - ((1 - pregame_prob) * fv_lose)) / pregame_prob
        else:
            implied_future_ev = self.payouts[rounds[next_idx]] 
            
        # Floor it at the next round's base payout just to protect against weird pregame data
        fv_win = max(implied_future_ev, self.payouts[rounds[next_idx]])

        # 3. Calculate Live FV using the true Future EV
        prob = max(0.0, min(1.0, live_win_prob / 100.0))
        return (prob * fv_win) + ((1 - prob) * fv_lose)