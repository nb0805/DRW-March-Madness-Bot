import asyncio
import aiohttp
from trading_client import Client
from espn_network import LiveDataFeed
from fv_calculator import FVCalculator
from orderexecution import QuantitativeExecutionEngine
from config import CONFIG

class LiveTradingBot(Client):
    def __init__(self, session, game_id, token, base_url, config):
        super().__init__(session=session, game_id=game_id, token=token, base_url=base_url)
        self.fv_calc = FVCalculator()
        self.engine = QuantitativeExecutionEngine(self.fv_calc, config, self) 
        self.live_feed = LiveDataFeed()
        
    async def poll_espn_background(self):
        print("📡 Sweeping ESPN every 5 seconds...")
        while True:
            new_states = await self.live_feed.update_all_games()
            if new_states:
                self.engine.current_game_states = new_states
                tracked = ", ".join(
                    [f"{k} vs {v['opponent']} (Spread: {v['pregame_spread']:+.1f} | Clock: {v['mins_remaining']:.1f}m)" 
                     for k, v in new_states.items() 
                     if 0.0 <= v['mins_remaining'] <= 40.0]
                )
                if tracked:
                    print(f"🏀 [LIVE SCOUT] Tracking: {tracked}")
            await asyncio.sleep(5.0) #  Fixed to 5 seconds

    async def on_orderbook_updates(self, order_books):
        await self.engine.on_orderbook_updates(order_books)

    async def on_fills(self, fills):
        for fill in fills:
            ticker = fill.display_symbol
            fill_qty = abs(fill.traded_qty) 
            fill_px = fill.px
            is_buy = fill.traded_qty > 0 

            print(f"[EXCHANGE FILL] Executed {fill.traded_qty} {ticker} @ ${fill_px:.2f}")

            if ticker not in self.engine.inventory:
                self.engine.inventory[ticker] = {"qty": 0, "vwap": 0.0}
            
            inv = self.engine.inventory[ticker]
            old_qty = inv["qty"]
            old_vwap = inv.get("vwap", 0.0)

            if is_buy and old_qty >= 0:
                inv["vwap"] = ((old_qty * old_vwap) + (fill_qty * fill_px)) / (old_qty + fill_qty)
                inv["qty"] += fill_qty
            elif not is_buy and old_qty <= 0:
                current_abs_qty = abs(old_qty)
                inv["vwap"] = ((current_abs_qty * old_vwap) + (fill_qty * fill_px)) / (current_abs_qty + fill_qty)
                inv["qty"] -= fill_qty
            elif is_buy and old_qty < 0:
                inv["qty"] += fill_qty
                if inv["qty"] == 0: inv["vwap"] = 0.0 
            elif not is_buy and old_qty > 0:
                inv["qty"] -= fill_qty
                if inv["qty"] == 0: inv["vwap"] = 0.0
                
            print(f"📊 [LEDGER UPDATED] {ticker} | Net Qty: {inv['qty']} | VWAP: ${inv['vwap']:.2f}")


           
            side = "BUY" if is_buy else "SELL"
            
            # Grab the math the bot used to make this decision
            math_state = self.engine.latest_math_state.get(ticker, {"fv": 0.0, "req_edge": 0.0})
            fv_at_execution = math_state["fv"]
            edge_at_execution = math_state["req_edge"] 
            
            # Fire the tracker
            asyncio.create_task(
                self.engine.track_markouts(ticker, side, fill_qty, fill_px, fv_at_execution, edge_at_execution)
            )

    async def start(self) -> None:
        print("🔍 Step 1: Skipping registration (avoiding 405 error)...")
        print("🔍 Step 2: Syncing initial positions...")
        try:
            await asyncio.wait_for(self.update_positions(), timeout=5.0)
            print(f"✅ Positions synced! Current holdings: {self.positions}")
        except asyncio.TimeoutError:
            print("❌ Position Sync TIMED OUT. Check VPN/Network.")
            return
        except Exception as e:
            print(f"❌ API Authentication Error: {e}")
            return

        print("🔍 Step 3: Launching ESPN Data Scout...")
        asyncio.create_task(self.poll_espn_background()) 

        print("🔍 Step 4: Opening WebSocket and Starting Execution...")
        asyncio.create_task(self._handle_messages())
        await super().socket_reader()

async def main():
    GAME_ID = 160               
    TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJuaXNoYW50YmhhdGpvYnNAZ21haWwuY29tIiwiZXhwIjoxNzc3NDA4MTA4fQ.uHkyo5vuyk1J5mxwKoffF1jvEO2S5yx9Lz8SfUyFm9I"   
    BASE_URL = "https://games.drw.com"
    
    active_config = CONFIG[CONFIG["ENV"]] 
    print(f"🚀 Booting Bot with Config: {active_config}")
    
    connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        bot = LiveTradingBot(session, GAME_ID, TOKEN, base_url=BASE_URL, config=active_config)
        await bot.start()

if __name__ == "__main__":
    asyncio.run(main()) # 