# ============================================================
# FloodRisk_R.R
# Estimate building structural flood losses by
# combining NC building data, flood depths, and FEMA HAZUS
# riverine depth-damage functions.
# ============================================================

library(dplyr)
library(tidyr)
library(purrr)
library(stringr)

# ------------------------------------------------------------
# 1. USER INPUTS
# ------------------------------------------------------------

#set your working directory
setwd("....")

#load data
buildings <- read.csv("designstorm_deps_at_build.csv")

#set all values of 0 to NA so that the FEMA curves don't apply in areas with no flooding, 
#otherwise you will end up with artificially high damages
buildings <- buildings %>%
  mutate(
    across(
      17:23,
      ~ na_if(.x, 0)
    )
  )

#load functions
##function that translates nc building classes to fema building classes using lookup tables
source("ncbldcls_to_femabldcls.R")
##function that calculates damage
source("calculate_damage.R")

hazus_bld_file <- "LOOKUP_TABLES\\Building_DDF_Riverine_LUT_Hazus4p0.csv"

found_lookup_file <- "LOOKUP_TABLES\\FOUND_LOOKUP.csv"
occup_lookup_file <- "LOOKUP_TABLES\\OCCUP_LOOKUP.csv"
story_lookup_file <- "LOOKUP_TABLES\\STORY_LOOKUP_JAB.csv"

# FEMA DDF depths: -4 through +24 ft at 1-ft increments
ddf_depths <- seq(-4, 24, by = 1)

# ------------------------------------------------------------
# 2. READ LOOKUP TABLES
# ------------------------------------------------------------

found_lookup <- read.csv(found_lookup_file, stringsAsFactors = FALSE)
occup_lookup <- read.csv(occup_lookup_file, stringsAsFactors = FALSE)
story_lookup <- read.csv(story_lookup_file, stringsAsFactors = FALSE)

# Match Python:
# NOT_PROVIDED -> NA
occup_lookup <- occup_lookup %>%
  mutate(Type = na_if(Type, "NOT_PROVIDED"))

story_lookup <- story_lookup %>%
  mutate(Type = case_when(
    Type %in% c("NOT PROVIDED", "NOT APPLICABLE") ~ NA_character_,
    TRUE ~ as.character(Type)
  ))

# ------------------------------------------------------------
# 3. BUILDING COLUMN DEFINITIONS
# ------------------------------------------------------------

BUILDING_COLUMNS <- list(
  FFE                  = "FFE",
  HAG                  = "LIDAR_HAG",
  OccupancyCode       = "OCCUP_TYPE",
  SpecificOccupancyCode = "BUILD_TYPE",
  FoundationCode      = "FOUND_TYPE",
  BuildingStories     = "NUM_STORY",
  BuildingValue       = "BLDG_VALUE",
  UniqueID             = "BLDG_ID"
)
# ------------------------------------------------------------
# 4. RECLASSIFY NC BUILDING CODES TO FEMA HAZUS CODES
# ------------------------------------------------------------

buildings_fema <- ncbldcls_to_femabldcls(
  buildings,
  occup_lookup,
  found_lookup,
  story_lookup
)

# ------------------------------------------------------------
# 5. LOAD FEMA HAZUS DEPTH-DAMAGE CURVES
# ------------------------------------------------------------

DDF_COLUMNS <- c(
  "SpecificOccupId",
  "m4", "m3", "m2", "m1",
  paste0("p", 0:24)
)

hazus_bld <- read.csv(
  hazus_bld_file,
  stringsAsFactors = FALSE,
  check.names = FALSE
)

# Retain only HAZUS DDF columns
hazus_bld <- hazus_bld %>%
  select(all_of(DDF_COLUMNS))

# Convert wide HAZUS table to a long format:
# SpecificOccupId | depth_ft | pct_damage
#
# HAZUS columns:
#   m4 m3 m2 m1 = -4, -3, -2, -1 ft
#   p0 ... p24  = 0 ... 24 ft

hazus_bld_long <- hazus_bld %>%
  pivot_longer(
    cols = -SpecificOccupId,
    names_to = "depth_code",
    values_to = "pct_damage_bld"
  ) %>%
  mutate(
    depth_ft = ddf_depths[
      match(depth_code, DDF_COLUMNS[-1])
    ]
  )

# ------------------------------------------------------------
# 6. LINEAR INTERPOLATION OF HAZUS DDFs
# ------------------------------------------------------------

#   * linearly interpolate between DDF points
#   * values below minimum depth = 0
#   * values above maximum depth = maximum DDF value

interp_ddf <- function(depth, x, y) {
  
  # Ensure x is sorted
  ord <- order(x)
  x <- x[ord]
  y <- y[ord]
  
  result <- approx(
    x = x,
    y = y,
    xout = depth,
    method = "linear",
    rule = 2
  )$y
  
  # Python np.interp(..., left=0)
  result[depth < min(x)] <- 0
  
  result
}

# ------------------------------------------------------------
# 7. CALCULATE DAMAGE FOR ONE (OR MORE) EVENT SETS/SCENARIOS
# ------------------------------------------------------------

buildings <- buildings_fema[,c(1:16)]
flood_depths <- buildings_fema[, c('X','BLDG_ID', 
                                   #insert the scenario name(s) here
                                   )]

damages <- calculate_damage(
  buildings = buildings_fema,
  flood_depths = flood_depths,
  hazus_bld_long = hazus_bld_long)

# ------------------------------------------------------------
# 8. CALCULATE SCENARIO TOTALS
# ------------------------------------------------------------

