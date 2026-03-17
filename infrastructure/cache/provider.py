from infrastructure.config import Config
from infrastructure.logger import logger
from infrastructure.cache.interface import CacheInterface
from infrastructure.cache.redis_cache import RedisCache

class CacheProvider:
    _instance = None

    @classmethod
    def get_cache(cls) -> CacheInterface:
        """
        Factory method to return the appropriate cache instance.
        Currently defaults to RedisCache as local cache is deprecated.
        """
        if cls._instance:
            return cls._instance

        cache_type = Config.CACHE_TYPE.lower()
        logger.info(f"[CacheProvider] initializing cache type: {cache_type}")

        if cache_type in ["redis", "dragon_fly", "remote", "valkey"]:
            cls._instance = RedisCache()
        
        return cls._instance
