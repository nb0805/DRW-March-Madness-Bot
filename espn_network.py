import asyncio
import aiohttp
class LiveDataFeed:
    def __init__(self):
        self.team_database = {
            "Arizona": {"espn_name": "Arizona", "kenpom": 38.88, "pregame_fv": 35},
            "Illinois": {"espn_name": "Illinois", "kenpom": 34.22, "pregame_fv": 28.5},
            "Michigan": {"espn_name": "Michigan", "kenpom": 38.96, "pregame_fv": 35},
            "UConn": {"espn_name": "UConn", "kenpom": 29.20, "pregame_fv": 27},
        }

        self.espn_url = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard"

    async def update_all_games(self):
        connector = aiohttp.TCPConnector(ssl=False)
        timeout = aiohttp.ClientTimeout(total=5)
        
        try:
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.get(self.espn_url) as response:
                    data = await response.json()
        except Exception as e:
            print(f"⚠️ ESPN Scout Timeout: {e}")
            return {} 

        live_states = {}
        espn_to_drw = {v["espn_name"]: k for k, v in self.team_database.items()}
        espn_to_kenpom = {v["espn_name"]: v["kenpom"] for k, v in self.team_database.items()}

        for event in data.get('events', []):
            competition = event['competitions'][0]
            team_a = competition['competitors'][0]['team']['shortDisplayName']
            team_b = competition['competitors'][1]['team']['shortDisplayName']
            
            for espn_name, drw_ticker in espn_to_drw.items():
                if espn_name in [team_a, team_b]:
                    if espn_name == team_a:
                        opponent_espn_name = team_b
                        my_score = int(competition['competitors'][0].get('score', '0') or '0')
                        opp_score = int(competition['competitors'][1].get('score', '0') or '0')
                    else:
                        opponent_espn_name = team_a
                        my_score = int(competition['competitors'][1].get('score', '0') or '0')
                        opp_score = int(competition['competitors'][0].get('score', '0') or '0')
                        
                    target_kenpom = espn_to_kenpom[espn_name]
                    opponent_kenpom = espn_to_kenpom.get(opponent_espn_name, target_kenpom) 
                    
                    live_spread = target_kenpom - opponent_kenpom
                    score_diff = my_score - opp_score
                    
                    status = competition['status']
                    period = status['period']
                    clock = status['clock']
                    state = status['type']['state']
                    
                    if state == 'post': mins = 0.0
                    elif state == 'pre': mins = 40.0
                    else: mins = 20.0 + (clock / 60.0) if period == 1 else clock / 60.0
                    
                    cfg = self.team_database[drw_ticker]
                    live_states[drw_ticker] = {
                        "score_diff": score_diff,
                        "mins_remaining": mins,
                        "pregame_spread": live_spread, 
                        "pregame_fv": cfg["pregame_fv"],
                        "opponent": opponent_espn_name
                    }
        return live_states
