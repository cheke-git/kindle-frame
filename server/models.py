from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


class RefreshTimer(BaseModel):
    hours: int = Field(default=2, ge=0, le=168)
    minutes: int = Field(default=0, ge=0, le=59)

    @model_validator(mode="after")
    def validate_minimum_interval(self) -> "RefreshTimer":
        total = self.hours * 60 + self.minutes
        if total < 1:
            raise ValueError("Refresh timer must be at least 1 minute.")
        return self


class PhotoOverlayConfig(BaseModel):
    notes: bool = True
    weather: bool = True
    date: bool = True


class DashboardWidgetsConfig(BaseModel):
    time: bool = True
    battery: bool = True
    weather: bool = True
    notes: bool = True
    photoControls: bool = True


class FrameConfig(BaseModel):
    refreshTimer: RefreshTimer = Field(default_factory=RefreshTimer)
    photoMode: Literal["random", "sequential"] = "random"
    orientation: Literal["portrait", "landscape"] = "portrait"
    showPhotoOverlay: bool = True
    photoOverlay: PhotoOverlayConfig = Field(default_factory=PhotoOverlayConfig)
    powerMode: Literal["deep-sleep", "tap-idle"] = "deep-sleep"
    syncOnManualWake: bool = True
    idleSleepSeconds: int = Field(default=45, ge=10, le=600)
    dashboardBrightness: int = Field(default=8, ge=0, le=24)
    timeFormat: Literal["12h", "24h"] = "12h"
    tempUnit: Literal["F", "C"] = "F"
    weatherLocation: str = Field(default="New Haven, CT", min_length=1, max_length=120)
    weatherLocations: list[str] = Field(default_factory=list, max_length=8)
    dashboardWidgets: DashboardWidgetsConfig = Field(default_factory=DashboardWidgetsConfig)


class PhotoOverlayPatch(BaseModel):
    notes: Optional[bool] = None
    weather: Optional[bool] = None
    date: Optional[bool] = None


class DashboardWidgetsPatch(BaseModel):
    time: Optional[bool] = None
    battery: Optional[bool] = None
    weather: Optional[bool] = None
    notes: Optional[bool] = None
    photoControls: Optional[bool] = None


class ConfigPatch(BaseModel):
    configUpdatedAt: Optional[str] = None
    refreshTimer: Optional[RefreshTimer] = None
    photoMode: Optional[Literal["random", "sequential"]] = None
    orientation: Optional[Literal["portrait", "landscape"]] = None
    showPhotoOverlay: Optional[bool] = None
    photoOverlay: Optional[PhotoOverlayPatch] = None
    powerMode: Optional[Literal["deep-sleep", "tap-idle"]] = None
    syncOnManualWake: Optional[bool] = None
    idleSleepSeconds: Optional[int] = Field(default=None, ge=10, le=600)
    dashboardBrightness: Optional[int] = Field(default=None, ge=0, le=24)
    timeFormat: Optional[Literal["12h", "24h"]] = None
    tempUnit: Optional[Literal["F", "C"]] = None
    weatherLocation: Optional[str] = Field(default=None, min_length=1, max_length=120)
    weatherLocations: Optional[list[str]] = Field(default=None, max_length=8)
    dashboardWidgets: Optional[DashboardWidgetsPatch] = None


class Note(BaseModel):
    id: str
    text: str
    author: str
    createdAt: str
    read: bool = False


class NoteCreate(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    author: str = Field(min_length=1, max_length=60)


class NoteUpdate(BaseModel):
    read: bool


class WeatherInfo(BaseModel):
    tempF: Optional[int] = None
    tempC: Optional[int] = None
    condition: str = "Unavailable"
    highF: Optional[int] = None
    lowF: Optional[int] = None
    highC: Optional[int] = None
    lowC: Optional[int] = None
    location: str = ""
    fetchedAt: Optional[str] = None


class DashboardData(BaseModel):
    weather: WeatherInfo
    latestNote: Optional[Note] = None
    unreadCount: int = 0
    notes: list[Note] = Field(default_factory=list)


class PhotoEntry(BaseModel):
    id: str
    sha256: str
    imageUrl: str
    naturalOrientation: Literal["portrait", "landscape"] = "portrait"
    caption: str = ""
    uploadedAt: str
    ownerInviteId: Optional[str] = None
    uploadedBy: Optional[str] = None


class InviteEntry(BaseModel):
    id: str
    code: str
    name: str
    maxPhotos: int = Field(default=5, ge=1, le=200)
    active: bool = True
    createdAt: str


class InviteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    maxPhotos: int = Field(default=5, ge=1, le=200)


class InviteUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    maxPhotos: Optional[int] = Field(default=None, ge=1, le=200)
    active: Optional[bool] = None


class PhotosReorder(BaseModel):
    order: list[str]


class ManifestResponse(BaseModel):
    version: int = 1
    updatedAt: str
    configUpdatedAt: str
    config: FrameConfig
    dashboard: DashboardData
    photos: list[PhotoEntry]
