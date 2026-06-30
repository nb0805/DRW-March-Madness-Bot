import os
import csv
import time
import asyncio
import uuid
import logging
import math

# ==========================================
# 1. INVISIBLE FLOW LOGGER SETUP
# ==========================================
def setup_flow_logger():
    flow_logger = logging.getLogger("FLOW")
    flow_logger.setLevel(logging.DEBUG) 
    flow_logger.propagate = False # Stops spamming the main terminal
    
    if not flow_logger.handlers:
        file_handler = logging.FileHandler("bot_flow.log", mode='a') 
        file_handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter('%(asctime)s | %(message)s', datefmt='%H:%M:%S')
        file_handler.setFormatter(formatter)
        flow_logger.addHandler(file_handler)
        
    return flow_logger

# ==========================================
# 2. EXECUTION ENGINE
# ==========================================
class QuantitativeExecutionEngine:
    def __init__(self, fv_calculator, config, bot): 
        self.engine = fv_calculator
        self.config = config
        self.bot = bot 
        self.current_game_states = {}
        self.current_round = "F4"
        self.max_pos = self.config.get("MAX_POS", 10)
        self.base_threshold = self.config.get("BASE_THRESHOLD", 0.05)
        
        self.inventory = {} 
        self.last_order_time = {} 

        self.latest_books = {}
        self.last_fv_print = {}
        self.latest_math_state = {}
        
        self.flow_logger = setup_flow_logger()
        
        self.csv_file = "markoutsLive5.csv"
        if not os.path.exists(self.csv_file):
            with open(self.csv_file, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(["Time", "Ticker", "Side", "Qty", "Fill_Px", "FV", "Init_Edge", "T+10s","T+30s", "T+60s","T+360s"])

    def calculate_edge_position_size(self, current_edge, req_edge, max_pos):
        STEP_SIZE = 0.02
        extra_edge = (current_edge - req_edge) 
        if extra_edge <= 0:
            return 0
        additional_lots = int(extra_edge / STEP_SIZE)
        return min(additional_lots, max_pos)

    def get_swept_volume_and_price(self, desired_qty, book_levels, is_buy):
        cumulative_qty = 0
        worst_price = 0.0
        LEVELS_TO_SWEEP = 3
        
        float_levels = {float(px): sz for px, sz in book_levels.items()}
        sorted_levels = sorted(float_levels.items(), key=lambda x: x[0], reverse=not is_buy)
        
        for i, (px, sz) in enumerate(sorted_levels):
            if i >= LEVELS_TO_SWEEP or cumulative_qty >= desired_qty:
                break
            qty_to_take = min(sz, desired_qty - cumulative_qty)
            cumulative_qty += qty_to_take
            worst_price = px  
            
        return cumulative_qty, worst_price

    def log_flow(self, flow):
        """Cleanly formats the Trace Flow dictionary and writes it to the log file."""
        log_str = f"[{flow['tick']}] {flow['ticker'].ljust(8)} | Pos: {str(flow['qty']).rjust(3)} | FV: ${flow['fv']:>5.2f} | Edge: {flow['edge']:>6.2f}% | Action: {flow['state'].ljust(11)} | {flow['reason']}"
        
        if flow["state"] == "SKIP":
            self.flow_logger.debug(log_str)
        elif "ENTRY" in flow["state"] or "PANIC" in flow["state"]:
            self.flow_logger.warning(log_str) # Highlights aggressive moves
        else:
            self.flow_logger.info(log_str)

    async def on_orderbook_updates(self, order_books):
        #BASE_THRESHOLD = 0.05
        SOFT_EXIT_EDGE = 0.03
        PANIC_EXIT_EDGE = 0.00  
        #MAX_POS = 5   
        self.latest_books = order_books 
        
        for ticker in order_books.keys():
            if ticker not in self.current_game_states:
                continue
            current_time = time.time()
            
            # 1. Initialize the Flow State for this exact cycle
            flow = {
                "tick": str(uuid.uuid4())[:5],
                "ticker": ticker,
                "state": "SKIP",    
                "reason": "N/A",    
                "fv": 0.0,
                "edge": 0.0,
                "qty": 0
            }
            
            # 2. Hard Limits & Data Checks
            if current_time - self.last_order_time.get(ticker, 0) < 0.5:
                flow["reason"] = "Latency Cooldown"
                self.log_flow(flow)
                continue
                
            ask = order_books[ticker].best_ask_px 
            bid = order_books[ticker].best_bid_px
            if ask is None or bid is None:
                flow["reason"] = "Hollow Orderbook"
                self.log_flow(flow)
                continue
                
            state = self.current_game_states[ticker]
            if state["mins_remaining"] >= 40.0 or state["mins_remaining"] <= 2.0:
                flow["reason"] = f"Clock out of bounds ({state['mins_remaining']:.1f}m)"
                self.log_flow(flow)
                continue

            # 3. Calculate Math & Dynamic Edge
            win_prob = self.engine.calculate_quant_win_prob(state["score_diff"], state["pregame_spread"], state["mins_remaining"])
            live_fv = self.engine.calculate_live_fv(self.current_round, win_prob, state["pregame_fv"], state["pregame_spread"])
            flow["fv"] = live_fv

            spread = ask - bid
            mid = (ask + bid) / 2.0
            req_edge = (spread / mid) + self.base_threshold

            self.latest_math_state[ticker] = {
                "fv": live_fv,
                "req_edge": req_edge
            }
            
            if current_time - self.last_fv_print.get(ticker, 0) > 60.0:
                print(f"📈 [FV TRACKER] {ticker.ljust(12)} | Live FV: ${live_fv:>5.2f} | Clock: {state['mins_remaining']:>4.1f}m")
                self.last_fv_print[ticker] = current_time

            # 4. Sync Inventory strictly from the DRW Websocket (Event-Driven)
            websocket_qty = self.bot.positions.get(ticker, 0)
            flow["qty"] = websocket_qty
            
            if ticker not in self.inventory:
                start_vwap = live_fv / (1 + req_edge) if websocket_qty > 0 else (live_fv / (1 - req_edge) if websocket_qty < 0 else 0.0)
                self.inventory[ticker] = {"qty": websocket_qty, "vwap": start_vwap}
            else:
                self.inventory[ticker]["qty"] = websocket_qty # Sync local ledger to reality
                
            inv = self.inventory[ticker]
            qty = inv["qty"]
            vwap = inv.get("vwap", 0.0)

            if qty != 0:
                inv["was_holding"] = True
            
            if qty > 0 and vwap > 0: average_edge = (live_fv - vwap) / vwap
            elif qty < 0 and vwap > 0: average_edge = (vwap - live_fv) / vwap
            else: average_edge = 0.0

            # ==========================================
            # 5. CORE TRADING LOGIC TREE
            # ==========================================

            if qty == 0:
                # LONG ENTRY
                if inv.get("was_holding", False):
                    print(f"🧹 {ticker} | Position squared off. Purging limit orders.")
                    await self.bot.purge_display_symbol(ticker)
                    inv["was_holding"] = False
                if ask < live_fv:
                    current_edge = (live_fv - ask) / ask
                    flow["edge"] = current_edge * 100
                    if current_edge >= req_edge:
                        size = self.calculate_edge_position_size(current_edge, req_edge, self.max_pos)
                        size, worst_price = self.get_swept_volume_and_price(abs(size), order_books[ticker].asks, is_buy=True) 
                        if size > 0:
                            flow["state"] = "BUY_ENTRY"
                            flow["reason"] = f"Initial Long Entry. Edge beats Req {req_edge*100:.1f}%"
                            print(f"🎯 {ticker} | Going LONG {size} lots. Edge: {current_edge:.2%}")
                            await self.execute_trade(ticker, worst_price, size, live_fv, current_edge)
                    else:
                        flow["reason"] = f"Edge {current_edge*100:.1f}% misses Req {req_edge*100:.1f}%"

                # SHORT ENTRY
                elif bid > live_fv:
                    current_edge = (bid - live_fv) / bid
                    flow["edge"] = current_edge * 100
                    if current_edge >= req_edge:
                        size = self.calculate_edge_position_size(current_edge, req_edge, self.max_pos)
                        size, worst_price = self.get_swept_volume_and_price(abs(size), order_books[ticker].bids, is_buy=False)
                        if size > 0: 
                            flow["state"] = "SELL_ENTRY"
                            flow["reason"] = f"Initial Short Entry. Edge beats Req {req_edge*100:.1f}%"
                            print(f"🎯 {ticker} | Going SHORT {size} lots. Edge: {current_edge:.2%}")
                            await self.execute_trade(ticker, worst_price, -size, live_fv, current_edge)
                    else:
                        flow["reason"] = f"Edge {current_edge*100:.1f}% misses Req {req_edge*100:.1f}%"
                
                else:
                    flow["reason"] = "No trade triggered in qty=0 condition."
            
            # --- LONG INVENTORY LOGIC ---
            elif qty > 0:
                long_edge = (live_fv - ask) / ask
                exit_edge = (live_fv - bid) / bid
                
                # 1. Scaling In
                if long_edge >= req_edge:#max(average_edge, req_edge):
                    flow["edge"] = long_edge * 100
                    remaining_space = max(0, self.max_pos - qty)
                    if remaining_space > 0:
                        size = self.calculate_edge_position_size(long_edge, average_edge, remaining_space)
                        size, worst_price = self.get_swept_volume_and_price(abs(size), order_books[ticker].asks, is_buy=True) 
                        if size > 0:
                            flow["state"] = "SCALE_LONG"
                            flow["reason"] = "Averaging UP in edge."
                            safe_price = min(worst_price, 0.99 * live_fv) 
                            print(f"📈 {ticker} | Scaling LONG {size} lots. Edge: {long_edge:.2%}")
                            await self.execute_trade(ticker, safe_price, size, live_fv, long_edge)
                            
                # 2. Soft Exit
                elif PANIC_EXIT_EDGE < exit_edge <= SOFT_EXIT_EDGE:
                    flow["edge"] = exit_edge * 100
                    flow["state"] = "SOFT_EXIT"
                    flow["reason"] = "Bleeding out inventory (Target Reached)."
                    print(f"📉 {ticker} | Edge dropping. Soft exit 1 lot. (Remaining: {qty-1})")
                    await self.execute_trade(ticker, bid, -1, live_fv, exit_edge)
                
                # 3. Panic Dump
                elif exit_edge <= PANIC_EXIT_EDGE:
                    flow["edge"] = exit_edge * 100
                    size, worst_price = self.get_swept_volume_and_price(max(1, int(abs(qty/2))), order_books[ticker].bids, is_buy=False)
                    if size > 0:
                       flow["state"] = "PANIC_DUMP"
                       flow["reason"] = "Edge collapsed. Wiping orderbook and placing limit."
                       print(f"🚨 {ticker} | Panic dumping {size} LONG positions.")
                       await self.bot.purge_display_symbol(ticker) # 
                       await self.execute_trade(ticker, ask - 0.01, -abs(size), live_fv, exit_edge, order_type="LIMIT")
                
                else:
                    flow["edge"] = exit_edge * 100
                    flow["reason"] = "Holding Long inventory safely."

            # --- SHORT INVENTORY LOGIC ---
            else:
                short_edge = (bid - live_fv) / bid
                exit_edge = (ask - live_fv) / live_fv 
                
                # 1. Scaling In
                if short_edge >= req_edge: #max(average_edge, req_edge):
                    flow["edge"] = short_edge * 100
                    remaining_space = max(0, self.max_pos - abs(qty))
                    if remaining_space > 0:
                        size = self.calculate_edge_position_size(short_edge, average_edge, remaining_space)
                        size, worst_price = self.get_swept_volume_and_price(abs(size), order_books[ticker].bids, is_buy=False) 
                        if size > 0:
                            flow["state"] = "SCALE_SHORT"
                            flow["reason"] = "Averaging UP in edge."
                            safe_price = max(worst_price, 1.01 * live_fv)  
                            print(f"📉 {ticker} | Scaling SHORT {size} lots. Edge: {short_edge:.2%}")
                            await self.execute_trade(ticker, safe_price, -size, live_fv, short_edge)
                            
                # 2. Soft Exit
                elif PANIC_EXIT_EDGE < exit_edge <= SOFT_EXIT_EDGE:
                    flow["edge"] = exit_edge * 100
                    flow["state"] = "SOFT_EXIT"
                    flow["reason"] = "Bleeding out inventory (Target Reached)."
                    print(f"📈 {ticker} | Edge dropping. Soft exit 1 lot. (Remaining: {abs(qty)-1})")
                    await self.execute_trade(ticker, ask, 1, live_fv, exit_edge)
                
                # 3. Panic Dump
                elif exit_edge <= PANIC_EXIT_EDGE:
                    flow["edge"] = exit_edge * 100
                    size, worst_price = self.get_swept_volume_and_price(max(1, int(abs(qty/2))), order_books[ticker].asks, is_buy=True)
                    if abs(size) > 0:
                       flow["state"] = "PANIC_DUMP"
                       flow["reason"] = "Edge collapsed. Wiping orderbook and placing limit."
                       print(f"🚨 {ticker} | Panic buying {size} SHORT positions.")
                       await self.bot.purge_display_symbol(ticker) 
                       await self.execute_trade(ticker, bid + 0.01, abs(size), live_fv, exit_edge, order_type="LIMIT")

                else:
                    flow["edge"] = exit_edge * 100
                    flow["reason"] = "Holding Short inventory safely."

            # 6. Save the snapshot of this cycle to the log file
            self.log_flow(flow)


    async def execute_trade(self, ticker, price, signed_qty, fv, edge, order_type="IOC"):
    
        price = min(max(round(price, 2), 16), 100.0)  
        
        try:
            await self.bot.send_order(
                display_symbol=ticker,
                px=price,
                qty=signed_qty,
                order_type=order_type
            )
            side = "BUY" if signed_qty > 0 else "SELL"
            #asyncio.create_task(self.track_markouts(ticker, side, signed_qty, price, fv, edge))
            self.last_order_time[ticker] = time.time()
            
        except Exception as e:
            print(f"❌ [NETWORK FAIL] Order dropped: {e}")

    async def track_markouts(self, ticker, side, qty, fill_px, fv, init_edge):
        markouts = []
        timestamp = time.strftime("%H:%M:%S")
        sleep_intervals = [10, 20, 30, 300] 
        
        for delay in sleep_intervals:
            await asyncio.sleep(delay)
            future_book = self.latest_books.get(ticker)
            
            if future_book:
                f_bids = future_book.bids if hasattr(future_book, 'bids') else {}
                f_asks = future_book.asks if hasattr(future_book, 'asks') else {}                
                
                f_best_bid = max([float(px) for px in f_bids.keys()]) if f_bids else None
                f_best_ask = min([float(px) for px in f_asks.keys()]) if f_asks else None
                
                if f_best_bid is not None and f_best_ask is not None: mid_px = (f_best_ask + f_best_bid) / 2.0
                elif f_best_bid is not None: mid_px = f_best_bid  
                elif f_best_ask is not None: mid_px = f_best_ask  
                else: mid_px = None       
                
                if mid_px is not None: markouts.append(round(mid_px, 2))
                else: markouts.append("N/A") 
            else:
                markouts.append("N/A") 
                
        with open(self.csv_file, 'a', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([timestamp, ticker, side, qty, fill_px, round(fv, 2), f"{init_edge*100:.2f}%", *markouts])