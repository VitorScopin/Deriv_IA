"""O sistema inteiro precisa (1) não ver vantagem onde não há e (2) achar vantagem real quando ela existe.
Mercados sintéticos com sementes fixas; sinais conferidos pelo livro prospectivo com regras de Rise/Fall."""
from scripts.avaliar_poder import run


def test_no_false_edge_on_random_walk():
    r = run("aleatorio", 7000, 12, 0.0, warm=800)
    assert r["veredito"] != "demonstrada"
    assert r["metodo_conjunto_status"] != "util"


def test_finds_planted_edge():
    r = run("vantagem", 7000, 11, 0.6, warm=800)
    assert r["veredito"] in ("demonstrada", "inconclusivo")
    assert r["acerto_acima_empate"] > r["empate_payout"]
