import logging
import sys
import os
import contextvars

# Context variable to store session ID safely across async tasks
session_context = contextvars.ContextVar("session_context", default=None)

class LoggerService:
    _logger = None

    class ContextFilter(logging.Filter):
        """
        Filter that injects session_id into the log record.
        """
        def filter(self, record):
            session_id = session_context.get()
            if session_id:
                record.session_id = f"[Session: {session_id}]"
            else:
                record.session_id = ""
            return True

    @classmethod
    def setup_logger(cls, name: str = "DoctorBot"):
        if cls._logger:
            return cls._logger

        logger = logging.getLogger(name)
        
        # Read LOG_LEVEL from env, default to INFO. 
        # Valid values: DEBUG, INFO, WARN, ERROR
        env_level = os.getenv("LOG_LEVEL", "INFO").upper()
        level = getattr(logging, env_level, logging.INFO)
        logger.setLevel(level)

        if not logger.handlers:
            handler = logging.StreamHandler(sys.stdout)
            
            # Enhanced format with session_id
            formatter = logging.Formatter(
                '%(asctime)s %(session_id)s [%(levelname)s] %(name)s: %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S'
            )
            handler.setFormatter(formatter)
            logger.addHandler(handler)
            logger.addFilter(cls.ContextFilter())
        
        cls._logger = logger
        return logger

    @classmethod
    def get_logger(cls):
        if not cls._logger:
            return cls.setup_logger()
        return cls._logger

# Export global logger for backward compatibility and ease of use
logger = LoggerService.get_logger()
