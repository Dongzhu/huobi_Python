from huobi.constant import *
from huobi.constant import MarketStatus as MarketStatusConstant


class MarketStatus:
    """
    The Huobi market status info.

    :member
        marketStatus: .
        haltStartTime: .
        haltEndTime: .
        haltReason:
        affectedSymbols:
    """

    def __init__(self):
        self.marketStatus = MarketStatusConstant.NORMAL
        self.haltStartTime = -1
        self.haltEndTime = -1
        self.affectedSymbols = ""
